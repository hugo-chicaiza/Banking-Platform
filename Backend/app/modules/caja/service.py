"""Reglas de negocio de Caja.

Las consultas respetan los permisos de WorkOS y el aislamiento por agencia.
Las operaciones de escritura deben ejecutarse en transacciones de BD.
"""

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from secrets import token_hex
from typing import Any, Literal

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.api.errors import problema
from app.core.config.settings import get_settings
from app.core.security.auth import Usuario
from app.core.security.operador import (
    agencia_de_consulta,
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.auth import agencias_repository
from app.modules.auth.service import proteger_apertura_caja
from app.modules.boveda.repository import vincular_asiento
from app.modules.caja import aprobacion_monetaria, reintentos
from app.modules.caja import repository as repo
from app.modules.caja.repository import Fila
from app.modules.caja.schemas import (
    AutorizacionCuadre,
    CajaFisica,
    Comprobante,
    ConteoFisico,
    CuadreCaja,
    CuadreCajaCreate,
    Desglose,
    Devolucion,
    DevolucionRequest,
    Dotacion,
    Jornada,
    JornadaOpen,
    MovimientoCaja,
    OperacionVentanilla,
    PageJornada,
    PageMovimientoCaja,
    RetiroVentanilla,
    SeriesBilletesRequest,
)
from app.modules.clientes import repository as clientes_repo
from app.modules.contabilidad.asientos import OperacionContable, generar_asiento
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.cuentas import repository as cuentas_repo
from app.modules.cuentas.service import (
    activar_si_corresponde,
    cuenta_operable,
    disponible,
)
from app.modules.parametros.general import verificar_funcion
from app.modules.parametros.service import comision as calcular_comisiones
from app.modules.transacciones import cobro_ventanilla
from app.modules.transacciones import repository as trx_repo
from app.modules.transacciones.contabilidad_ventanilla import DependenciasVentanilla
from app.modules.transacciones.dependencias import (
    DatosAsiento,
    DependenciasOperacion,
    contabilizar_operacion,
)

ROLES_GLOBALES = frozenset({"CONTADOR", "AUDITOR", "ADMIN"})


def agencia_consultable(
    usuario: Usuario,
    pedida: str | None,
    roles_globales: frozenset[str],
) -> str | None:
    """Determina qué agencia puede consultar un usuario.

    Los roles globales pueden consultar cualquier agencia.
    Los demás usuarios solamente pueden consultar su agencia asignada.
    """

    return agencia_de_consulta(usuario, pedida)


def _caja(fila: Fila) -> CajaFisica:
    """Convierte una fila SQL al modelo CajaFisica."""

    return CajaFisica(
        id_caja_fisica=fila["IdCajaFisica"],
        id_agencia=fila["IdAgencia"],
        codigo_caja=fila["CodigoCaja"],
        estado=fila["Estado"],
        descripcion_estado=fila["DescripcionEstado"],
        limite_efectivo_caja=fila["LimiteEfectivoCaja"],
    )


# ---------------------------------------------------------------------
# CAJ-01: Listado de cajas físicas
# ---------------------------------------------------------------------


def listar_cajas_fisicas(
    conn: Connection,
    usuario: Usuario,
    id_agencia: str | None,
    activa: bool | None,
) -> list[CajaFisica]:
    """Lista cajas físicas según los permisos de agencia."""

    agencia = agencia_consultable(
        usuario,
        id_agencia,
        frozenset({"ADMIN"}),
    )

    filas = repo.listar_cajas_fisicas(
        conn,
        agencia,
        activa,
    )

    return [_caja(fila) for fila in filas]


# ---------------------------------------------------------------------
# CAJ-02: Consulta de jornadas
# ---------------------------------------------------------------------


SORT_JORNADAS = frozenset(
    {
        "idJornadaCaja",
        "idUsuario",
        "idCajaFisica",
        "idAgencia",
        "fechaHoraApertura",
        "fechaHoraCierre",
        "dineroInicial",
        "estado",
    }
)


def _jornada(fila: Fila) -> Jornada:
    """Convierte una fila SQL al modelo Jornada."""

    return Jornada(
        id_jornada_caja=fila["IdJornadaCaja"],
        id_usuario=fila["IdUsuario"],
        id_caja_fisica=fila["IdCajaFisica"],
        id_agencia=fila["IdAgencia"].strip(),
        fecha_hora_apertura=fila["FechaHoraApertura"],
        fecha_hora_cierre=fila["FechaHoraCierre"],
        dinero_inicial=fila["DineroInicial"],
        estado=fila["Estado"],
        observacion=fila["Observacion"],
    )


def listar_jornadas(
    conn: Connection,
    *,
    usuario: Usuario,
    id_agencia: str | None,
    id_usuario: int | None,
    estado: str | None,
    desde: date | None,
    hasta: date | None,
    page: int,
    page_size: int,
    sort: str,
) -> PageJornada:
    """Consulta paginada de jornadas con restricciones por agencia."""

    # Validar agencia autorizada.
    agencia = agencia_consultable(
        usuario,
        id_agencia,
        frozenset({"CONTADOR", "AUDITOR"}),
    )

    # Validar rango de fechas.
    if desde is not None and hasta is not None and desde > hasta:
        raise problema(
            400,
            "RANGO_FECHAS_INVALIDO",
            "La fecha desde no puede ser posterior a hasta.",
        )

    if hasta == date.max:
        raise problema(
            400,
            "FECHA_HASTA_INVALIDA",
            "La fecha hasta está fuera del rango permitido.",
        )

    # Validar ordenamiento permitido.
    partes = sort.split(",")

    if (
        len(partes) != 2
        or partes[0] not in SORT_JORNADAS
        or partes[1] not in {"asc", "desc"}
    ):
        raise problema(
            400,
            "ORDEN_INVALIDO",
            "El ordenamiento solicitado no es válido.",
        )

    # Consultar únicamente la agencia autorizada.
    filas, total = repo.listar_jornadas(
        conn,
        id_agencia=agencia,
        id_usuario=id_usuario,
        estado=estado,
        desde=desde,
        hasta=hasta,
        page=page,
        page_size=page_size,
        sort=sort,
    )

    return PageJornada(
        items=[_jornada(fila) for fila in filas],
        page=page,
        page_size=page_size,
        total=total,
    )


# --- CAJ-05: detalle de jornada ---


def jornada_no_encontrada() -> Exception:
    return problema(
        404,
        "JORNADA_NO_ENCONTRADA",
        "La jornada no existe.",
    )


def verificar_alcance(
    usuario: Usuario,
    id_interno: int | None,
    jornada: Fila,
    permitidos: tuple[str, ...],
) -> str:
    """Comprueba acceso global, por agencia o por propiedad de jornada."""

    roles = set(usuario.roles) & set(permitidos)

    if roles & ROLES_GLOBALES:
        try:
            exigir_agencia_autorizada(usuario, str(jornada["IdAgencia"]).strip())
        except HTTPException as exc:
            if exc.status_code == 403:
                raise jornada_no_encontrada() from None
            raise
        return "GLOBAL"

    if "SUPERVISOR" in roles:
        try:
            exigir_agencia_autorizada(usuario, str(jornada["IdAgencia"]).strip())
        except HTTPException as exc:
            if exc.status_code == 403:
                raise jornada_no_encontrada() from None
            raise
        if jornada["IdAgencia"] == exigir_agencia(usuario):
            return "SUPERVISOR"
        raise jornada_no_encontrada()

    if "CAJERO" in roles:
        if jornada["IdUsuario"] == exigir_id_interno(id_interno):
            return "CAJERO"
        raise jornada_no_encontrada()

    raise problema(
        403,
        "SIN_PERMISO",
        "No tiene permiso para esta operación.",
    )


ROLES_CONSULTA_JORNADA = ("CAJERO", "SUPERVISOR", "CONTADOR")


def jornada_visible(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    permitidos: tuple[str, ...] = ROLES_CONSULTA_JORNADA,
) -> Fila:
    fila = repo.obtener_jornada(conn, id_jornada)

    if fila is None:
        raise jornada_no_encontrada()

    verificar_alcance(
        usuario,
        id_interno,
        fila,
        permitidos,
    )

    return fila


def obtener_jornada(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
) -> Jornada:
    return _jornada(jornada_visible(conn, usuario, id_interno, id_jornada))


# --- CAJ-08: dotaciones de la jornada ----------


def _dotacion(fila: Fila, bajo_minimo: bool | None = None) -> Dotacion:
    return Dotacion(
        id_dotacion_caja=fila["IdDotacionCaja"],
        id_jornada_caja=fila["IdJornadaCaja"],
        id_boveda=fila["IdBoveda"],
        tipo_dotacion=fila["TipoDotacion"],
        monto=fila["Monto"],
        id_movimiento_boveda=fila["IdMovimientoBoveda"],
        id_asiento_contable=fila.get("IdAsientoContable"),
        boveda_bajo_minimo=bajo_minimo,
        estado=fila["Estado"],
    )


def listar_dotaciones(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
) -> list[Dotacion]:
    jornada_visible(conn, usuario, id_interno, id_jornada)
    return [_dotacion(fila) for fila in repo.listar_dotaciones(conn, id_jornada)]


# --- CAJ-12: movimientos de caja ----------


def orden_desde_texto(
    sort: str | None,
    permitidos: Mapping[str, str],
    defecto: tuple[str, str],
) -> tuple[str, str]:
    """Valida el orden solicitado mediante una lista blanca."""
    if sort is None:
        return defecto

    campo, _, direccion = sort.partition(",")
    direccion = direccion or "asc"

    if campo not in permitidos or direccion not in ("asc", "desc"):
        raise problema(
            400,
            "ORDEN_INVALIDO",
            "El orden solicitado no es válido.",
        )

    return campo, direccion


def rango_fechas(
    desde: date | None,
    hasta: date | None,
) -> tuple[datetime | None, datetime | None]:
    """Convierte fechas a intervalos de días completos."""
    if desde is not None and hasta is not None and desde > hasta:
        raise problema(
            400,
            "RANGO_FECHAS_INVALIDO",
            "La fecha desde es posterior a hasta.",
        )

    inicio = datetime.combine(desde, time.min) if desde is not None else None

    fin = (
        datetime.combine(hasta + timedelta(days=1), time.min)
        if hasta is not None
        else None
    )

    return inicio, fin


def listar_movimientos(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    page: int,
    page_size: int,
    sort: str | None,
) -> PageMovimientoCaja:
    jornada_visible(conn, usuario, id_interno, id_jornada)

    orden = orden_desde_texto(
        sort,
        repo.ORDEN_MOVIMIENTOS,
        ("fechaHora", "asc"),
    )

    filas, total = repo.listar_movimientos(
        conn,
        id_jornada,
        orden,
        (page - 1) * page_size,
        page_size,
    )

    return PageMovimientoCaja(
        items=[
            MovimientoCaja(
                id_movimiento_caja=f["IdMovimientoCaja"],
                id_transaccion=f["IdTransaccion"],
                id_jornada_caja=f["IdJornadaCaja"],
                id_tipo_movimiento=f["IdTipoMovimiento"],
                codigo_tipo_movimiento=f["CodigoTipoMovimiento"],
                naturaleza=f["Naturaleza"],
                monto=f["Monto"],
                fecha_hora=f["FechaHora"],
                observacion=f["Observacion"],
                id_asiento_contable=f["IdAsientoContable"],
            )
            for f in filas
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


# --- CAJ-14: consultar cuadre ----------


def decimal(valor: Any) -> Decimal:
    return valor if isinstance(valor, Decimal) else Decimal(str(valor))


CENTAVO = Decimal("0.01")


def saldo_esperado(totales: Mapping[str, Any]) -> Decimal:
    """Inicial + dotaciones + depósitos + pagos - retiros - devoluciones."""
    esperado = (
        decimal(totales["SaldoInicial"])
        + decimal(totales["TotalDotaciones"])
        + decimal(totales["TotalDepositos"])
        + decimal(totales["TotalPagos"])
        - decimal(totales["TotalRetiros"])
        - decimal(totales["TotalDevolucionesBoveda"])
    )
    return esperado.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def estado_por_diferencia(diferencia: Decimal) -> str:
    if diferencia == 0:
        return "CUADRADO"
    return "SOBRANTE" if diferencia > 0 else "FALTANTE"


def _cuadre(fila: Fila) -> CuadreCaja:
    return CuadreCaja(
        id_cuadre_caja=fila["IdCuadreCaja"],
        id_jornada_caja=fila["IdJornadaCaja"],
        id_usuario=fila["IdUsuario"],
        fecha_hora_cuadre=fila["FechaHoraCuadre"],
        saldo_inicial=fila["SaldoInicial"],
        total_dotaciones=fila["TotalDotaciones"],
        total_depositos=fila["TotalDepositos"],
        total_retiros=fila["TotalRetiros"],
        total_pagos=fila["TotalPagos"],
        total_devoluciones_boveda=fila["TotalDevolucionesBoveda"],
        saldo_esperado=saldo_esperado(fila),
        saldo_final_fisico=fila["SaldoFinalFisico"],
        diferencia_dinero=fila["DiferenciaDinero"],
        estado_cuadre=fila["EstadoCuadre"],
        id_autorizado_por=fila["IdAutorizadoPor"],
        id_fecha_contable=fila["IdFechaContable"],
        observaciones=fila["Observaciones"],
    )


def cuadre_no_encontrado() -> Exception:
    return problema(
        404,
        "CUADRE_NO_ENCONTRADO",
        "La jornada no tiene cuadre.",
    )


def obtener_cuadre(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
) -> CuadreCaja:
    jornada_visible(conn, usuario, id_interno, id_jornada)

    fila = repo.obtener_cuadre_de_jornada(conn, id_jornada)

    if fila is None:
        raise cuadre_no_encontrado()

    return _cuadre(fila)


# --- CAJ-06: cancelación de jornada ----------


def jornada_bloqueada(
    conn: Connection,
    id_jornada: int,
) -> Fila:
    jornada = repo.obtener_jornada(
        conn,
        id_jornada,
        bloquear=True,
    )

    if jornada is None:
        raise jornada_no_encontrada()

    return jornada


def _recargar_jornada(
    conn: Connection,
    id_jornada: int,
) -> Jornada:
    fila = repo.obtener_jornada(conn, id_jornada)

    if fila is None:
        raise RuntimeError("La jornada desapareció dentro de la transacción")

    return _jornada(fila)


def cancelar_jornada(
    conn: Connection,
    usuario: Usuario,
    id_jornada: int,
    motivo: str,
    ip: str,
) -> Jornada:
    with (
        auditar(
            "CANCELAR_JORNADA",
            "Caja.JornadasCaja",
            usuario,
            ip,
            f"jornada={id_jornada}",
            str(id_jornada),
        ) as registro,
        conn.begin(),
    ):
        jornada = jornada_bloqueada(
            conn,
            id_jornada,
        )

        verificar_alcance(
            usuario,
            None,
            jornada,
            ("SUPERVISOR",),
        )

        if jornada["Estado"] != "ABIERTA":
            raise problema(
                409,
                "JORNADA_NO_ABIERTA",
                "La jornada no está ABIERTA.",
            )

        if repo.jornada_tiene_actividad(
            conn,
            id_jornada,
        ):
            raise problema(
                409,
                "JORNADA_CON_MOVIMIENTOS",
                "La jornada ya tiene movimientos.",
            )

        if not repo.cancelar_jornada(
            conn,
            id_jornada,
            motivo,
        ):
            raise problema(
                409,
                "JORNADA_NO_ABIERTA",
                "La jornada no está ABIERTA.",
            )

        registro.confirmar(conn)
        return _recargar_jornada(
            conn,
            id_jornada,
        )


# --- CAJ-03: apertura de jornada ----------


def abrir_jornada(
    conn: Connection,
    conn_seguridad: Connection,
    usuario: Usuario,
    id_interno: int | None,
    datos: JornadaOpen,
    ip: str,
) -> Jornada:
    with auditar(
        "ABRIR_JORNADA",
        "Caja.JornadasCaja",
        usuario,
        ip,
        f"caja={datos.id_caja_fisica}",
    ) as registro:
        id_cajero = exigir_id_interno(id_interno)

        with proteger_apertura_caja(conn_seguridad, id_cajero, usuario), conn.begin():
            caja = repo.obtener_caja_fisica(
                conn,
                datos.id_caja_fisica,
            )

            if caja is None:
                raise problema(
                    422,
                    "CAJA_FISICA_NO_ENCONTRADA",
                    "La caja física no existe.",
                )

            settings = get_settings()
            if (
                settings.e104_verificar_asignacion_caja
                or settings.e104_corte_asignacion_caja
            ) and (
                agencias_repository.principal_asignada(conn_seguridad, id_cajero)
                != caja["IdAgencia"].strip()
            ):
                raise problema(
                    409,
                    "CAJERO_NO_ASIGNADO_A_AGENCIA",
                    "La agencia de la caja no coincide con la asignación institucional.",
                )

            if not settings.e104_corte_asignacion_caja and not repo.cajero_asignado(
                conn,
                id_cajero,
                caja["IdAgencia"],
            ):
                raise problema(
                    409,
                    "CAJERO_NO_ASIGNADO_A_AGENCIA",
                    "No tiene asignación vigente en la agencia de la caja.",
                )

            if (
                repo.jornada_abierta_de_usuario(
                    conn,
                    id_cajero,
                )
                is not None
            ):
                raise problema(
                    409,
                    "CAJERO_YA_TIENE_JORNADA_ABIERTA",
                    "Ya tiene una jornada abierta.",
                )

            if (
                repo.jornada_abierta_de_caja(
                    conn,
                    datos.id_caja_fisica,
                )
                is not None
            ):
                raise problema(
                    409,
                    "CAJA_EN_USO",
                    "La caja física ya tiene una jornada abierta.",
                )

            if not caja["Estado"]:
                raise problema(
                    409,
                    "CAJA_INACTIVA",
                    "La caja física no está activa.",
                )

            id_jornada = repo.insertar_jornada(
                conn,
                id_cajero,
                datos.id_caja_fisica,
                caja["IdAgencia"],
                datos.dinero_inicial,
                datos.observacion,
            )

            registro.id_registro = str(id_jornada)

            registro.confirmar(conn)
            return _recargar_jornada(
                conn,
                id_jornada,
            )


# --- CAJ-04: jornada actual del cajero ----------


def jornada_actual(
    conn: Connection,
    id_interno: int | None,
) -> Jornada:
    fila = repo.jornada_abierta_de_usuario(
        conn,
        exigir_id_interno(id_interno),
        bloquear=False,
    )

    if fila is None:
        raise problema(
            404,
            "SIN_JORNADA_ABIERTA",
            "No tiene una jornada abierta.",
        )

    return _jornada(fila)


# --- CAJ-07: dotación ----------


def desglose_json(desglose: list[Desglose]) -> str:
    return json.dumps(
        [
            {
                "IdDenominacion": d.id_denominacion,
                "Cantidad": d.cantidad,
            }
            for d in desglose
        ]
    )


def fecha_contable(conn: Connection, fecha_hora: datetime | None = None) -> int:
    id_fecha = (
        repo.id_fecha_contable(conn)
        if fecha_hora is None
        else repo.id_fecha_contable(conn, fecha_hora)
    )

    if id_fecha is None:
        raise problema(
            500,
            "CALENDARIO_SIN_FECHA",
            "El calendario contable no tiene fechas cargadas para este período",
        )

    return id_fecha


def validar_custodia(
    modo: str,
    actor: int,
    autorizado_por: int,
    id_cajero: int,
) -> None:
    if autorizado_por == id_cajero:
        raise problema(
            409,
            "DOBLE_CUSTODIA_VIOLADA",
            "Quien autoriza debe ser distinto del cajero.",
        )

    if modo == "SUPERVISOR" and autorizado_por != actor:
        raise problema(
            422,
            "AUTORIZADOR_NO_COINCIDE",
            "autorizadoPor debe ser el usuario que autoriza.",
        )


def verificar_autorizador(modo: str, autorizado_por: int) -> None:
    """Con el cajero como actor, autorizadoPor llega en el cuerpo (D-11): al menos
    debe ser un supervisor Activo. Con el supervisor como actor ya coincide con él.
    """
    if modo == "CAJERO" and not repo.autorizador_vigente(autorizado_por):
        raise problema(
            422,
            "AUTORIZADOR_NO_VALIDO",
            "autorizadoPor no corresponde a un supervisor activo.",
        )


def monto_de_desglose(conn: Connection, desglose: list[Desglose]) -> Decimal:
    """Suma valor facial x cantidad; 422 si alguna denominación no existe."""
    valores = repo.valores_denominaciones(
        conn,
        [d.id_denominacion for d in desglose],
    )

    if len(valores) != len(desglose):
        raise problema(
            422,
            "DENOMINACION_NO_ENCONTRADA",
            "Una denominación no existe.",
        )

    return sum(
        (decimal(valores[d.id_denominacion]) * d.cantidad for d in desglose),
        Decimal(0),
    )


# --- CAJ-13: generar cuadre ----------


def _recargar_cuadre(conn: Connection, id_cuadre: int) -> CuadreCaja:
    fila = repo.obtener_cuadre(conn, id_cuadre)

    if fila is None:
        raise RuntimeError("El cuadre desapareció dentro de la transacción")

    return _cuadre(fila)


def _totales(conn: Connection, id_jornada: int) -> Fila:
    totales = repo.calcular_totales(conn, id_jornada)

    if totales is None:
        raise jornada_no_encontrada()

    return totales


def generar_cuadre(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: CuadreCajaCreate,
    ip: str,
) -> CuadreCaja:
    with auditar(
        "GENERAR_CUADRE",
        "Caja.CuadreCaja",
        usuario,
        ip,
        f"jornada={id_jornada}",
    ) as registro:
        exigir_id_interno(id_interno)

        with conn.begin():
            jornada = jornada_bloqueada(conn, id_jornada)

            verificar_alcance(
                usuario,
                id_interno,
                jornada,
                ("CAJERO",),
            )

            if usuario.id_organizacion:
                aprobacion_monetaria.verificar_sin_pendientes(
                    usuario.id_organizacion, id_jornada
                )

            if jornada["Estado"] == "CANCELADA":
                raise problema(
                    409,
                    "JORNADA_CANCELADA",
                    "La jornada está CANCELADA.",
                )

            if jornada["Estado"] != "ABIERTA":
                raise problema(
                    409,
                    "JORNADA_NO_ABIERTA",
                    "La jornada no está ABIERTA.",
                )

            if repo.obtener_cuadre_de_jornada(
                conn,
                id_jornada,
                bloquear=True,
            ):
                raise problema(
                    409,
                    "CUADRE_YA_EXISTE",
                    "La jornada ya tiene un cuadre.",
                )

            id_cuadre = repo.insertar_cuadre(
                conn,
                id_jornada,
                jornada["IdUsuario"],
                _totales(conn, id_jornada),
                fecha_contable(conn),
                datos.observaciones,
            )

            registro.id_registro = str(id_cuadre)

            registro.confirmar(conn)
            return _recargar_cuadre(conn, id_cuadre)


# --- CAJ-16: conteo físico ----------


def registrar_conteo(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: ConteoFisico,
    ip: str,
) -> CuadreCaja:
    """Recalcula los totales y registra el efectivo contado."""
    with auditar(
        "REGISTRAR_CONTEO",
        "Caja.CuadreCaja",
        usuario,
        ip,
        f"jornada={id_jornada}",
    ) as registro:
        exigir_id_interno(id_interno)

        with conn.begin():
            jornada = jornada_bloqueada(conn, id_jornada)

            verificar_alcance(
                usuario,
                id_interno,
                jornada,
                ("CAJERO",),
            )

            if jornada["Estado"] == "CANCELADA":
                raise problema(
                    409,
                    "JORNADA_CANCELADA",
                    "La jornada está CANCELADA.",
                )

            if jornada["Estado"] != "ABIERTA":
                raise problema(
                    409,
                    "CUADRE_YA_CERRADO",
                    "El cuadre ya fue cerrado.",
                )

            cuadre = repo.obtener_cuadre_de_jornada(
                conn,
                id_jornada,
                bloquear=True,
            )

            if cuadre is None:
                raise cuadre_no_encontrado()

            registro.id_registro = str(cuadre["IdCuadreCaja"])

            if cuadre["IdAutorizadoPor"] is not None:
                raise problema(
                    409,
                    "CUADRE_YA_CERRADO",
                    "El cuadre ya fue cerrado.",
                )

            totales = _totales(conn, id_jornada)

            fisico = decimal(datos.saldo_final_fisico)

            diferencia = fisico - saldo_esperado(totales)

            # CuadreCaja guarda solo el último conteo: el anterior queda en la
            # auditoría para que una reescritura no borre el rastro (A-15).
            registro.detalle = (
                f"conteoAnterior={cuadre['SaldoFinalFisico']}"
                f" conteo={fisico} diferencia={diferencia}"
            )

            if not repo.registrar_conteo(
                conn,
                cuadre["IdCuadreCaja"],
                totales,
                fisico,
                diferencia,
                estado_por_diferencia(diferencia),
                datos.observaciones,
            ):
                raise problema(
                    409,
                    "CUADRE_YA_CERRADO",
                    "El cuadre ya fue cerrado.",
                )

            registro.confirmar(conn)
            return _recargar_cuadre(
                conn,
                cuadre["IdCuadreCaja"],
            )


# --- CAJ-15: devolución a bóveda ----------


def registrar_devolucion(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: DevolucionRequest,
    ip: str,
) -> Devolucion:
    """Registra una devolución de efectivo a bóveda."""
    with auditar(
        "REGISTRAR_DEVOLUCION",
        "Caja.DevolucionesCaja",
        usuario,
        ip,
        f"jornada={id_jornada} cuadre={datos.id_cuadre_caja}"
        f" boveda={datos.id_boveda_destino}",
    ) as registro:
        actor = exigir_id_interno(id_interno)

        with conn.begin():
            jornada = jornada_bloqueada(conn, id_jornada)

            modo = verificar_alcance(
                usuario,
                actor,
                jornada,
                ("CAJERO", "SUPERVISOR"),
            )

            if jornada["Estado"] == "CANCELADA":
                raise problema(
                    409,
                    "JORNADA_CANCELADA",
                    "La jornada está CANCELADA.",
                )

            if jornada["Estado"] != "ABIERTA":
                raise problema(
                    409,
                    "JORNADA_NO_ABIERTA",
                    "La jornada no está ABIERTA.",
                )

            cuadre = repo.obtener_cuadre_de_jornada(
                conn,
                id_jornada,
                bloquear=True,
            )

            if cuadre is None:
                raise problema(
                    409,
                    "CUADRE_NO_GENERADO",
                    "La jornada aún no tiene cuadre.",
                )

            if cuadre["IdCuadreCaja"] != datos.id_cuadre_caja:
                raise problema(
                    422,
                    "CUADRE_NO_CORRESPONDE",
                    "El cuadre no pertenece a la jornada.",
                )

            if cuadre["IdAutorizadoPor"] is not None:
                raise problema(
                    409,
                    "CUADRE_YA_CERRADO",
                    "El cuadre ya fue cerrado.",
                )

            validar_custodia(
                modo,
                actor,
                datos.autorizado_por,
                jornada["IdUsuario"],
            )

            verificar_autorizador(modo, datos.autorizado_por)

            salida = repo.registrar_devolucion(
                conn,
                id_jornada,
                datos.id_cuadre_caja,
                datos.id_boveda_destino,
                datos.autorizado_por,
                desglose_json(datos.desglose),
                datos.observacion,
            )

            id_devolucion = int(salida["IdDevolucionCaja"])
            registro.id_registro = str(id_devolucion)
            id_movimiento = int(salida["IdMovimientoBoveda"])

            fila = repo.obtener_devolucion(
                conn,
                id_devolucion,
            )

            if fila is None:
                raise RuntimeError("La devolución no se encontró tras registrarla")

            ahora = ahora_ecuador()
            id_asiento = generar_asiento(
                conn,
                OperacionContable(
                    codigo_plantilla="DEV_CAJA",
                    clave_evento=f"DEVOLUCION_CAJA:{id_devolucion}",
                    id_agencia=jornada["IdAgencia"].strip(),
                    id_fecha_contable=cuadre["IdFechaContable"],
                    id_usuario=actor,
                    fecha_hora=ahora,
                    importes={"PRINCIPAL": decimal(fila["Monto"])},
                ),
            )
            vincular_asiento(conn, id_movimiento, id_asiento)
            registro.confirmar(
                conn,
                objetivo="Boveda.MovimientoBoveda",
                id_objetivo=str(id_movimiento),
                cambios={"idDevolucionCaja": registro.id_registro},
            )
            return Devolucion(
                id_devolucion_caja=fila["IdDevolucionCaja"],
                id_jornada_caja=fila["IdJornadaCaja"],
                id_cuadre_caja=fila["IdCuadreCaja"],
                id_boveda_destino=fila["IdBovedaDestino"],
                monto=fila["Monto"],
                id_movimiento_boveda=fila["IdMovimientoBoveda"],
                supera_limite_maximo=bool(salida["SuperaLimiteMaximo"]),
            )


# --- CAJ-17: autorización del cuadre ----------


def exigir_conteo_vigente(conn: Connection, id_jornada: int, cuadre: Fila) -> None:
    """409 si los totales cambiaron después del último conteo físico.

    Una devolución o una dotación posterior al conteo cambia el saldo esperado.
    Autorizar ese conteo dejaría la jornada sin salida: CAJ-18 lo rechaza por
    desactualizado y CAJ-16 ya no admite un conteo nuevo sobre un cuadre autorizado.
    """
    if saldo_esperado(_totales(conn, id_jornada)) != saldo_esperado(cuadre):
        raise problema(
            409,
            "CUADRE_DESACTUALIZADO",
            "Hubo movimientos después del conteo; registre el conteo otra vez.",
        )


def autorizar_cuadre(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: AutorizacionCuadre,
    ip: str,
) -> CuadreCaja:
    """Autoriza un cuadre mediante IdAutorizadoPor."""
    with auditar(
        "AUTORIZAR_CUADRE",
        "Caja.CuadreCaja",
        usuario,
        ip,
        f"jornada={id_jornada}",
    ) as registro:
        actor = exigir_id_interno(id_interno)

        with conn.begin():
            jornada = jornada_bloqueada(conn, id_jornada)

            verificar_alcance(
                usuario,
                actor,
                jornada,
                ("SUPERVISOR",),
            )

            if jornada["Estado"] != "ABIERTA":
                raise problema(
                    409,
                    "JORNADA_NO_ABIERTA",
                    "La jornada no está ABIERTA.",
                )

            cuadre = repo.obtener_cuadre_de_jornada(
                conn,
                id_jornada,
                bloquear=True,
            )

            if cuadre is None:
                raise cuadre_no_encontrado()

            registro.id_registro = str(cuadre["IdCuadreCaja"])

            validar_custodia(
                "SUPERVISOR",
                actor,
                datos.autorizado_por,
                cuadre["IdUsuario"],
            )

            if cuadre["SaldoFinalFisico"] is None:
                raise problema(
                    409,
                    "CUADRE_PENDIENTE_DE_CONTEO",
                    "El cuadre no tiene conteo físico.",
                )

            if cuadre["IdAutorizadoPor"] is not None:
                raise problema(
                    409,
                    "CUADRE_YA_AUTORIZADO",
                    "El cuadre ya fue autorizado.",
                )

            exigir_conteo_vigente(conn, id_jornada, cuadre)

            if (
                cuadre["EstadoCuadre"] in ("SOBRANTE", "FALTANTE")
                and not datos.observaciones
            ):
                raise problema(
                    422,
                    "OBSERVACION_REQUERIDA",
                    "Un cuadre con sobrante o faltante exige observaciones.",
                )

            if not repo.autorizar_cuadre(
                conn,
                cuadre["IdCuadreCaja"],
                actor,
                datos.observaciones,
            ):
                raise problema(
                    409,
                    "CUADRE_YA_AUTORIZADO",
                    "El cuadre ya fue autorizado.",
                )

            registro.confirmar(conn)
            return _recargar_cuadre(
                conn,
                cuadre["IdCuadreCaja"],
            )


# --- CAJ-18: cierre de jornada ----------


def cerrar_jornada(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    ip: str,
) -> Jornada:
    """Cierra una jornada después de validar su cuadre."""
    with auditar(
        "CERRAR_JORNADA",
        "Caja.JornadasCaja",
        usuario,
        ip,
        f"jornada={id_jornada}",
        str(id_jornada),
    ) as registro:
        actor = exigir_id_interno(id_interno)

        with conn.begin():
            jornada = jornada_bloqueada(conn, id_jornada)

            verificar_alcance(
                usuario,
                actor,
                jornada,
                ("CAJERO",),
            )

            if usuario.id_organizacion:
                aprobacion_monetaria.verificar_sin_pendientes(
                    usuario.id_organizacion, id_jornada
                )

            if jornada["Estado"] == "CERRADA":
                raise problema(
                    409,
                    "JORNADA_YA_CERRADA",
                    "La jornada ya está CERRADA.",
                )

            if jornada["Estado"] != "ABIERTA":
                raise problema(
                    409,
                    "JORNADA_CANCELADA",
                    "La jornada está CANCELADA.",
                )

            cuadre = repo.obtener_cuadre_de_jornada(
                conn,
                id_jornada,
                bloquear=True,
            )

            if cuadre is None:
                raise problema(
                    409,
                    "CUADRE_NO_GENERADO",
                    "La jornada aún no tiene cuadre.",
                )

            if cuadre["SaldoFinalFisico"] is None:
                raise problema(
                    409,
                    "CUADRE_PENDIENTE_DE_CONTEO",
                    "El cuadre no tiene conteo físico.",
                )

            # Comprobar que los totales no cambiaron
            # después del conteo físico.
            exigir_conteo_vigente(conn, id_jornada, cuadre)

            # Si existe diferencia, exigir autorización.
            if (
                decimal(cuadre["DiferenciaDinero"]) != 0
                and cuadre["IdAutorizadoPor"] is None
            ):
                raise problema(
                    409,
                    "CUADRE_NO_AUTORIZADO",
                    "El cuadre no tiene autorización del supervisor.",
                )

            # Registrar el cierre.
            if not repo.cerrar_jornada(conn, id_jornada):
                raise problema(
                    409,
                    "JORNADA_YA_CERRADA",
                    "La jornada ya está CERRADA.",
                )

            registro.confirmar(conn)
            return _recargar_jornada(conn, id_jornada)


# --- CAJ-09: depósito en ventanilla ----------

# Códigos de Transacciones.TipoTransaccion que admite la ventanilla. Naturaleza, estado
# y si afecta saldo se leen de esa tabla; el evento es REGISTRAR_<CODIGO> (catálogo
# Auditoria.TipoEvento; la prueba del catálogo lo exige para cada valor).
TipoVentanilla = Literal["Deposito", "Retiro"]


def evento_ventanilla(tipo: str) -> str:
    return f"REGISTRAR_{tipo.upper()}"


def _tipo_configurado(conn: Connection, tipo: str) -> dict:
    """Tipo de transacción desde la base; sin él (o inactivo) la operación no corre."""
    fila = trx_repo.tipo_transaccion(conn, tipo)
    if fila is None or fila["Estado"] != "A" or fila["Naturaleza"] not in ("C", "D"):
        raise problema(
            500,
            "CONFIGURACION_INCOMPLETA",
            "Falta configurar el tipo de transacción.",
        )
    return fila


def _validar_desglose(
    conn: Connection,
    datos: OperacionVentanilla,
    obligatorio: bool,
) -> None:
    if datos.desglose is None:
        if obligatorio:
            raise problema(
                422,
                "DESGLOSE_REQUERIDO",
                "El depósito exige el desglose.",
            )
        return

    if monto_de_desglose(conn, datos.desglose) != datos.monto:
        raise problema(
            422,
            "DESGLOSE_NO_COINCIDE_CON_MONTO",
            "La suma del desglose no es igual al monto.",
        )


def _comprobante(
    conn: Connection,
    fila: Fila,
    denominaciones: list[Desglose] | None,
    descripcion: str,
) -> Comprobante:
    return Comprobante(
        id_transaccion=fila["IdTransaccion"],
        numero_comprobante=str(fila["NumeroComprobante"]).strip(),
        tipo_transaccion=fila["TipoTransaccion"],
        estado=fila["Estado"],
        codigo_respuesta=str(fila["CodigoRespuesta"]).strip(),
        descripcion_respuesta=descripcion,
        monto=fila["Monto"],
        comision=decimal(
            trx_repo.comision_de(
                conn,
                fila["IdTransaccion"],
            )
        ),
        saldo_disponible=(
            None
            if fila["TipoTransaccion"] == "Deposito"
            else disponible(conn, fila["IdCuenta"])
        ),
        denominaciones=denominaciones,
        fecha_hora_sistema=fila["FechaHoraSistema"],
        numero_autorizacion=fila["NumeroAutorizacion"],
    )


def _validar_repeticion(
    previa: Fila,
    tipo: TipoVentanilla,
    datos: OperacionVentanilla,
    id_jornada: int,
    id_cajero: int,
) -> None:
    """Un reintento debe ser la misma operación del mismo cajero."""

    if (
        previa["TipoTransaccion"] != tipo
        or previa["IdCuenta"] != datos.id_cuenta
        or decimal(previa["Monto"]) != datos.monto
        or previa["IdJornadaCaja"] != id_jornada
        or previa["CreadoPor"] != id_cajero
    ):
        raise problema(
            409,
            "REGISTRO_UNICO_REUTILIZADO",
            "El registroUnico ya se usó en otra operación.",
        )


def verificar_operable_en_ventanilla(
    conn: Connection, id_cuenta: int, naturaleza: str
) -> None:
    """Titular Activo y producto que admite operaciones presenciales.

    Falla cerrada: sin datos del titular o del producto, la operación no sigue.
    """
    operable, motivos = cuenta_operable(conn, id_cuenta, naturaleza, "VENT")
    if not operable:
        codigo = motivos[0]
        if codigo == "CUENTA_NO_ENCONTRADA":
            codigo = "CLIENTE_NO_ACTIVO"
        detalles = {
            "CLIENTE_NO_ACTIVO": "El cliente no está Activo.",
            "PRODUCTO_SIN_OPERACION_PRESENCIAL": "El producto no admite ventanilla.",
            "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO": (
                "El certificado requiere el flujo contable de aportes."
            ),
            "CUENTA_NO_ACTIVA": "La cuenta no admite este movimiento.",
            "MENOR_SIN_TUTOR": "La cuenta del menor no tiene un tutor autorizado vigente.",
        }
        raise problema(409, codigo, detalles[codigo])


def _validar_limite_institucional(
    conn: Connection,
    datos: OperacionVentanilla,
    id_canal: int,
    tipo: TipoVentanilla,
    fecha: date,
    agencia: str,
    roles: tuple[str, ...],
) -> bool:
    asignaciones = get_settings().e111_grupos_workos
    grupos = tuple(sorted({asignaciones[rol] for rol in roles if rol in asignaciones}))
    limite = cuentas_repo.limite_institucional(
        conn, id_canal, fecha, tipo=tipo, grupo=grupos or None, agencia=agencia.strip()
    )
    if limite is None:
        return False
    por_operacion = limite["MontoMaximoOperacion"]
    if por_operacion is not None and datos.monto > por_operacion:
        raise problema(
            422,
            "LIMITE_INSTITUCIONAL_EXCEDIDO",
            "La operación supera el máximo institucional por operación.",
        )
    por_dia = limite["MontoMaximoDiario"]
    if por_dia is not None:
        usado = trx_repo.monto_diario_operaciones(
            conn, datos.id_cuenta, id_canal, tipo, fecha
        )
        if usado + datos.monto > por_dia:
            raise problema(
                422,
                "LIMITE_INSTITUCIONAL_EXCEDIDO",
                "La operación supera el máximo diario institucional.",
            )

    umbral = limite.get("MontoRequiereAprobacion")
    return umbral is not None and datos.monto >= umbral


def _error_autorizacion(
    codigo: str, autorizacion: Fila, datos: OperacionVentanilla, ingreso: bool
) -> HTTPException:
    if codigo == "51":
        return problema(
            422,
            "FONDOS_INSUFICIENTES",
            "El disponible no cubre el monto y la comisi?n.",
            monto_requerido=(
                f"{datos.monto + decimal(autorizacion['Comision']):.2f}"
                if not ingreso and autorizacion["Comision"] is not None
                else None
            ),
        )
    if codigo == "05" and not ingreso:
        return problema(409, "CUENTA_NO_ACTIVA", "La cuenta no est? Activa.")
    return problema(422, "OPERACION_RECHAZADA", "La operaci?n fue rechazada.")


class _RechazoVentanilla(Exception):
    def __init__(
        self, error: HTTPException, codigo: str, agencia: str, fecha_hora: datetime
    ) -> None:
        super().__init__(codigo)
        self.error = error
        self.codigo = codigo
        self.agencia = agencia
        self.fecha_hora = fecha_hora


@contextmanager
def _persistir_rechazo_al_revertir(
    conn: Connection,
    usuario: Usuario,
    ip: str,
    deps: DependenciasOperacion,
    cajero: int,
    id_jornada: int,
    datos: OperacionVentanilla,
    tipo: TipoVentanilla,
    huella: bytes | None,
) -> Iterator[None]:
    try:
        yield
    except _RechazoVentanilla as rechazo:
        if not isinstance(deps, DependenciasVentanilla) or huella is None:
            raise rechazo.error from None
        with (
            auditar(
                "TRX_RECHAZADA",
                "Transacciones.RechazoVentanillaSinCuenta"
                if rechazo.codigo == "14"
                else "Transacciones.Transaccion",
                usuario,
                ip,
                f"jornada={id_jornada} codigo={rechazo.codigo}",
            ) as auditoria,
            conn.begin(),
        ):
            previa = trx_repo.buscar_por_registro_unico(
                conn, datos.registro_unico, clave_ventanilla=True
            )
            if previa is not None:
                if rechazo.agencia == str(previa["IdAgencia"] or "").strip():
                    _validar_repeticion(previa, tipo, datos, id_jornada, cajero)
                    reintentos.recuperar(conn, previa["IdTransaccion"], huella)
                raise problema(
                    409,
                    "REGISTRO_UNICO_REUTILIZADO",
                    "El registroUnico ya se usó en otra operación.",
                )
            reintentos.recuperar_sin_cuenta(
                conn,
                datos.registro_unico,
                huella,
                rechazo.agencia,
                id_jornada,
                cajero,
                tipo,
            )
            if rechazo.codigo == "14":
                id_tx = reintentos.guardar_sin_cuenta(
                    conn,
                    datos,
                    huella,
                    rechazo.agencia,
                    id_jornada,
                    cajero,
                    tipo,
                    rechazo.fecha_hora,
                    rechazo.error,
                )
            else:
                id_tx, _ = _insertar_transaccion_ventanilla(
                    conn,
                    deps,
                    tipo,
                    datos,
                    id_jornada,
                    cajero,
                    ip,
                    rechazo.agencia,
                    rechazo.fecha_hora,
                    rechazo.codigo,
                )
                reintentos.guardar_rechazo(conn, id_tx, huella, rechazo.error)
            auditoria.id_registro = str(id_tx)
            try:
                auditoria.confirmar(conn)
            except SQLAlchemyError as error:
                raise problema(
                    503,
                    "AUDITORIA_OPERACION_NO_DISPONIBLE",
                    "No se pudo registrar la auditoría de la operación.",
                ) from error
        raise rechazo.error from None


def _insertar_transaccion_ventanilla(
    conn: Connection,
    deps: DependenciasOperacion,
    tipo: TipoVentanilla,
    datos: OperacionVentanilla,
    id_jornada: int,
    cajero: int,
    ip: str,
    agencia: str,
    fecha_hora: datetime,
    codigo: str,
) -> tuple[int, int]:
    id_fecha = fecha_contable(conn, fecha_hora)
    numeracion = (
        deps.numerar_ventanilla(conn, fecha_hora, agencia.strip())
        if isinstance(deps, DependenciasVentanilla)
        else deps.numerar(conn, tipo, "Normal")
    )
    registro_unico = datos.registro_unico
    if isinstance(deps, DependenciasVentanilla):
        for _ in range(5):
            candidato = token_hex(6).upper()
            if (
                candidato != datos.registro_unico
                and trx_repo.buscar_por_registro_unico(conn, candidato) is None
            ):
                registro_unico = candidato
                break
        else:
            raise problema(
                503,
                "NUMERACION_NO_DISPONIBLE",
                "No se pudo emitir el registro institucional.",
            )
    id_tx = trx_repo.insertar_transaccion(
        conn,
        {
            "numero_comprobante": numeracion.numero_comprobante,
            "secuencial": numeracion.secuencial,
            "registro_unico": registro_unico,
            "numero_autorizacion": numeracion.numero_autorizacion,
            "mti": "0200",
            "codigo_procesamiento": numeracion.codigo_procesamiento,
            "stan": numeracion.stan,
            "rrn": numeracion.rrn,
            "tipo_operacion": "Normal",
            "tipo_transaccion": tipo,
            "id_cuenta": datos.id_cuenta,
            "id_cuenta_destino": None,
            "id_canal": deps.id_canal_ventanilla,
            "id_agencia": agencia,
            "id_jornada": id_jornada,
            "id_relacionada": None,
            "monto": datos.monto,
            "codigo_pais": deps.codigo_pais_origen,
            "codigo_respuesta": codigo,
            "ip": ip,
            "estado": "Completada" if codigo == "00" else "Rechazada",
            "creado_por": cajero,
            "id_fecha_contable": id_fecha,
            "fecha_hora": fecha_hora,
        },
    )
    if isinstance(deps, DependenciasVentanilla):
        trx_repo.vincular_clave_ventanilla(conn, id_tx, datos.registro_unico)
    return id_tx, id_fecha


def _error_jornada_ventanilla(
    conn: Connection, jornada: Fila, id_jornada: int
) -> HTTPException | None:
    if jornada["Estado"] != "ABIERTA":
        return problema(
            409,
            "JORNADA_NO_ABIERTA",
            "La jornada no está ABIERTA.",
        )

    if not repo.dotacion_inicial_registrada(
        conn,
        id_jornada,
    ):
        return problema(
            409,
            "DOTACION_INICIAL_PENDIENTE",
            "La jornada no opera sin la dotación INICIAL.",
        )

    if (
        repo.obtener_cuadre_de_jornada(
            conn,
            id_jornada,
        )
        is not None
    ):
        return problema(
            409,
            "JORNADA_EN_CUADRE",
            "La jornada ya tiene cuadre; no admite operaciones.",
        )
    return None


def operacion_ventanilla(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: OperacionVentanilla,
    ip: str,
    deps: DependenciasOperacion,
    tipo: TipoVentanilla,
    *,
    id_solicitud_aprobada: int | None = None,
) -> tuple[Comprobante, bool]:
    """Depósito o retiro. Devuelve (comprobante, es_repeticion)."""

    if id_solicitud_aprobada is not None and not conn.in_transaction():
        raise RuntimeError("La ejecucion aprobada requiere la transaccion de E0-08.")

    with auditar(
        evento_ventanilla(tipo),
        "Transacciones.Transaccion",
        usuario,
        ip,
        f"jornada={id_jornada} cuenta={datos.id_cuenta}"
        f" registroUnico={datos.registro_unico}",
    ) as registro:
        deps.verificar_habilitadas()
        cajero = exigir_id_interno(id_interno)
        huella = (
            reintentos.huella_peticion(datos)
            if isinstance(deps, DependenciasVentanilla)
            else None
        )

        with (
            _persistir_rechazo_al_revertir(
                conn,
                usuario,
                ip,
                deps,
                cajero,
                id_jornada,
                datos,
                tipo,
                huella if id_solicitud_aprobada is None else None,
            ),
            conn.begin() if id_solicitud_aprobada is None else nullcontext(),
        ):
            if isinstance(deps, DependenciasVentanilla):
                fecha_hora = conn.execute(
                    text("""
                        SELECT CONVERT(datetime2, SYSDATETIMEOFFSET()
                            AT TIME ZONE 'SA Pacific Standard Time')
                    """)
                ).scalar_one()
                if tipo == "Deposito" or id_solicitud_aprobada is not None:
                    verificar_funcion(
                        conn,
                        "FUNCION_CAJA_DEPOSITO"
                        if tipo == "Deposito"
                        else "FUNCION_CAJA_RETIRO",
                        fecha_hora.date(),
                        usuario.agencia(),
                    )
            else:
                fecha_hora = ahora_ecuador()
            previa = trx_repo.buscar_por_registro_unico(
                conn,
                datos.registro_unico,
                **({"clave_ventanilla": True} if huella is not None else {}),
            )

            if previa is not None:
                if exigir_agencia(usuario) != str(previa["IdAgencia"] or "").strip():
                    raise problema(
                        409,
                        "REGISTRO_UNICO_REUTILIZADO",
                        "El registroUnico ya se usó en otra operación.",
                    )
                _validar_repeticion(
                    previa,
                    tipo,
                    datos,
                    id_jornada,
                    cajero,
                )

                registro.id_registro = str(previa["IdTransaccion"])
                if huella is not None:
                    resultado = reintentos.recuperar(
                        conn, previa["IdTransaccion"], huella
                    )
                    if resultado is not None:
                        return resultado, True

                return (
                    _comprobante(
                        conn,
                        previa,
                        None,
                        "Repetición idempotente",
                    ),
                    True,
                )

            if huella is not None:
                reintentos.recuperar_sin_cuenta(
                    conn,
                    datos.registro_unico,
                    huella,
                    exigir_agencia(usuario),
                    id_jornada,
                    cajero,
                    tipo,
                )

            jornada = jornada_bloqueada(
                conn,
                id_jornada,
            )

            verificar_alcance(
                usuario,
                cajero,
                jornada,
                ("CAJERO",),
            )

            if (
                id_solicitud_aprobada is None
                and huella is not None
                and usuario.id_organizacion
            ):
                aprobacion_monetaria.recuperar_pendiente(
                    usuario,
                    id_jornada,
                    datos,
                    tipo,
                    cajero,
                    jornada["IdAgencia"].strip(),
                )
            error_jornada = _error_jornada_ventanilla(conn, jornada, id_jornada)
            if error_jornada is not None and not isinstance(
                deps, DependenciasVentanilla
            ):
                raise error_jornada

            configurado = _tipo_configurado(conn, tipo)
            # Crédito a la cuenta = entra efectivo a la caja (depósito); débito = sale
            ingreso = configurado["Naturaleza"] == "C"

            if tipo == "Deposito":
                # Mantiene el orden titular → cuenta de los flujos de Clientes.
                titular = cuentas_repo.obtener_titular_cuenta(conn, datos.id_cuenta)
                if titular is not None:
                    clientes_repo.bloquear_cliente(conn, titular)

            cuenta = trx_repo.obtener_cuenta(
                conn,
                datos.id_cuenta,
            )

            if cuenta is None:
                raise _RechazoVentanilla(
                    problema(422, "CUENTA_NO_ENCONTRADA", "La cuenta no existe."),
                    "14",
                    jornada["IdAgencia"].strip(),
                    fecha_hora,
                )

            if error_jornada is not None:
                raise _RechazoVentanilla(
                    error_jornada, "05", jornada["IdAgencia"].strip(), fecha_hora
                )

            try:
                _validar_desglose(conn, datos, obligatorio=ingreso)
                estado_cuenta = cuenta["Estado"]
                estados_admitidos = (
                    {"Activa", "PendienteDeposito", "Inactiva", "Bloqueada"}
                    if tipo == "Deposito"
                    else {"Activa"}
                )
                if estado_cuenta not in estados_admitidos:
                    raise problema(
                        409,
                        "CUENTA_NO_ACTIVA",
                        "La cuenta no está Activa.",
                    )

                verificar_operable_en_ventanilla(
                    conn, datos.id_cuenta, configurado["Naturaleza"]
                )
                if estado_cuenta == "PendienteDeposito":
                    activar_si_corresponde(conn, datos.id_cuenta, datos.monto, cajero)
            except HTTPException as error:
                codigo_error = (
                    error.detail.get("code") if isinstance(error.detail, dict) else None
                )
                if codigo_error not in {
                    "CUENTA_NO_ACTIVA",
                    "CLIENTE_NO_ACTIVO",
                    "PRODUCTO_SIN_OPERACION_PRESENCIAL",
                    "CERTIFICADO_REQUIERE_APORTE_ESPECIALIZADO",
                    "MENOR_SIN_TUTOR",
                    "MONTO_BAJO_APERTURA",
                    "DESGLOSE_REQUERIDO",
                    "DESGLOSE_NO_COINCIDE_CON_MONTO",
                }:
                    raise
                raise _RechazoVentanilla(
                    error, "05", jornada["IdAgencia"].strip(), fecha_hora
                ) from error

            if tipo == "Retiro" and isinstance(deps, DependenciasVentanilla):
                presentante = (
                    datos.id_cliente_presentante
                    if isinstance(datos, RetiroVentanilla)
                    else None
                )
                if presentante is None or not trx_repo.cliente_puede_retirar(
                    conn, datos.id_cuenta, presentante, fecha_hora.date()
                ):
                    raise _RechazoVentanilla(
                        problema(
                            422,
                            "PRESENTANTE_NO_AUTORIZADO",
                            "El presentante debe ser titular o autorizado vigente.",
                        ),
                        "05",
                        jornada["IdAgencia"].strip(),
                        fecha_hora,
                    )

            id_canal = deps.id_canal_ventanilla
            if isinstance(
                deps, DependenciasVentanilla
            ) and not trx_repo.operacion_permitida_en_canal(conn, tipo, id_canal):
                raise _RechazoVentanilla(
                    problema(
                        422,
                        "OPERACION_NO_PERMITIDA_EN_CANAL",
                        "El canal no permite la operación.",
                    ),
                    "05",
                    jornada["IdAgencia"].strip(),
                    fecha_hora,
                )
            requiere_aprobacion = False
            if not ingreso or isinstance(deps, DependenciasVentanilla):
                try:
                    requiere_aprobacion = _validar_limite_institucional(
                        conn,
                        datos,
                        id_canal,
                        tipo,
                        fecha_hora.date(),
                        jornada["IdAgencia"],
                        usuario.roles,
                    )
                except HTTPException as error:
                    if error.status_code != 422:
                        raise
                    raise _RechazoVentanilla(
                        error, "61", jornada["IdAgencia"].strip(), fecha_hora
                    ) from error
            cobros = (
                calcular_comisiones(
                    conn,
                    tipo,
                    id_canal,
                    datos.id_cuenta,
                    fecha_hora,
                    monto_operacion=datos.monto,
                )
                if isinstance(deps, DependenciasVentanilla)
                else None
            )
            total_cobros = sum((c.monto_cobrar for c in cobros or []), Decimal(0))
            autorizacion = trx_repo.autorizar_operacion(
                conn,
                datos.id_cuenta,
                id_canal,
                tipo,
                datos.monto,
                fecha_hora=fecha_hora,
                **({"comision_aplicada": total_cobros} if cobros is not None else {}),
            )
            codigo = str(autorizacion["CodigoRespuesta"] or "").strip()

            if codigo != "00":
                error = _error_autorizacion(codigo, autorizacion, datos, ingreso)
                if (
                    codigo == "14"
                    or len(codigo) != 2
                    or not codigo.isascii()
                    or not codigo.isdecimal()
                ):
                    raise error
                raise _RechazoVentanilla(
                    error, codigo, jornada["IdAgencia"].strip(), fecha_hora
                )
            comision = decimal(autorizacion["Comision"] or 0)
            descripcion = str(autorizacion["Mensaje"] or "Aprobada")
            if not ingreso and saldo_esperado(_totales(conn, id_jornada)) < datos.monto:
                raise _RechazoVentanilla(
                    problema(
                        409,
                        "EFECTIVO_INSUFICIENTE_EN_CAJA",
                        "La caja no tiene efectivo para el retiro.",
                    ),
                    "05",
                    jornada["IdAgencia"].strip(),
                    fecha_hora,
                )

            if requiere_aprobacion and id_solicitud_aprobada is None:
                aprobacion_monetaria.solicitar(
                    conn,
                    usuario,
                    id_jornada,
                    datos,
                    tipo,
                    cajero,
                    jornada["IdAgencia"].strip(),
                    fecha_hora.date(),
                    ip,
                )

            id_transaccion, id_fecha = _insertar_transaccion_ventanilla(
                conn,
                deps,
                tipo,
                datos,
                id_jornada,
                cajero,
                ip,
                jornada["IdAgencia"],
                fecha_hora,
                "00",
            )

            if id_solicitud_aprobada is not None:
                conn.execute(
                    text("""
                        UPDATE Transacciones.Transaccion SET IdSolicitud=:solicitud
                        WHERE IdTransaccion=:transaccion
                    """),
                    {"solicitud": id_solicitud_aprobada, "transaccion": id_transaccion},
                )

            registro.id_registro = str(id_transaccion)

            trx_repo.aplicar_movimiento_cuenta(
                conn,
                id_transaccion,
                datos.id_cuenta,
                configurado["Naturaleza"],
                None,
                datos.monto,
                id_fecha,
            )

            if cobros is not None:
                cobro_ventanilla.registrar(conn, id_transaccion, cobros)
            elif comision > 0:
                deps.registrar_comision(
                    conn,
                    id_transaccion,
                    comision,
                )

            id_asiento = contabilizar_operacion(
                conn,
                deps,
                DatosAsiento(
                    id_transaccion=id_transaccion,
                    tipo_transaccion=tipo,
                    tipo_operacion="Normal",
                    monto=datos.monto,
                    id_agencia=jornada["IdAgencia"],
                    id_fecha_contable=id_fecha,
                ),
            )

            naturaleza = "I" if ingreso else "E"

            id_tipo = trx_repo.id_tipo_movimiento_caja(
                conn,
                deps.codigo_tipo_movimiento_caja(
                    tipo,
                    naturaleza,
                ),
                naturaleza,
            )

            if id_tipo is None:
                raise problema(
                    500,
                    "CONFIGURACION_INCOMPLETA",
                    "Falta configurar el tipo de movimiento de caja.",
                )

            trx_repo.insertar_movimiento_caja(
                conn,
                id_transaccion,
                id_jornada,
                jornada["IdAgencia"],
                id_tipo,
                datos.monto,
                datos.observacion,
                id_asiento,
                id_fecha,
            )

            fila = trx_repo.obtener_transaccion(
                conn,
                id_transaccion,
            )

            if fila is None:
                raise RuntimeError("La transacción no se encontró tras registrarla")

            denominaciones = datos.desglose if not ingreso else None
            comprobante = _comprobante(conn, fila, denominaciones, descripcion)
            if huella is not None:
                reintentos.guardar(conn, comprobante, huella)

            try:
                registro.confirmar(conn)
            except SQLAlchemyError as error:
                raise problema(
                    503,
                    "AUDITORIA_OPERACION_NO_DISPONIBLE",
                    "No se pudo registrar la auditoría de la operación.",
                ) from error
            return comprobante, False


# --- CAJ-10: series de billetes ----------


def registrar_series(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_transaccion: int,
    datos: SeriesBilletesRequest,
    ip: str,
) -> None:
    """Registra las series de billetes de un depósito completado."""

    no_encontrada = problema(
        404,
        "TRANSACCION_NO_ENCONTRADA",
        "La transacción no existe.",
    )

    with auditar(
        "REGISTRAR_SERIES",
        "Boveda.BilleteSerie",
        usuario,
        ip,
        (
            f"transaccion={id_transaccion} "
            f"denominacion={datos.id_denominacion} "
            f"cantidad={datos.cantidad_declarada}"
        ),
        str(id_transaccion),
    ) as registro:
        cajero = exigir_id_interno(id_interno)

        with conn.begin():
            transaccion = trx_repo.obtener_transaccion(
                conn,
                id_transaccion,
                bloquear=True,
            )

            if transaccion is None or transaccion["IdJornadaCaja"] is None:
                raise no_encontrada

            jornada = repo.obtener_jornada(
                conn,
                transaccion["IdJornadaCaja"],
                bloquear=True,
            )

            if jornada is None:
                raise no_encontrada

            try:
                verificar_alcance(
                    usuario,
                    cajero,
                    jornada,
                    ("CAJERO",),
                )
            except HTTPException as exc:
                # No revelar información de transacciones ajenas.
                if exc.status_code == 404:
                    raise no_encontrada from None
                raise

            if (
                transaccion["TipoTransaccion"] != "Deposito"
                or transaccion["TipoOperacion"] != "Normal"
                or transaccion["Estado"] != "Completada"
            ):
                raise problema(
                    409,
                    "TRANSACCION_NO_ES_DEPOSITO",
                    ("La transacción no es un depósito completado de ventanilla."),
                )

            if jornada["Estado"] != "ABIERTA":
                raise problema(
                    409,
                    "JORNADA_NO_ABIERTA",
                    "La jornada no está ABIERTA.",
                )

            repo.registrar_series(
                conn,
                id_transaccion,
                datos.id_denominacion,
                datos.cantidad_declarada,
                json.dumps(datos.series),
            )
            registro.confirmar(conn)
