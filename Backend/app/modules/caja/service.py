"""Reglas de negocio de Caja.

Las consultas respetan los permisos de WorkOS y el aislamiento por agencia.
Las operaciones de escritura deben ejecutarse en transacciones de BD.
"""

import hashlib
import json
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal, NoReturn

from fastapi import HTTPException
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import (
    agencia_de_consulta,
    auditar,
    exigir_agencia,
    exigir_agencia_autorizada,
    exigir_id_interno,
)
from app.modules.aprobaciones import reemplazo
from app.modules.aprobaciones.auditoria import ContextoAuditoria, encolar
from app.modules.aprobaciones.identidad import Actor
from app.modules.auth import agencias_repository
from app.modules.auth.service import proteger_apertura_caja
from app.modules.boveda.repository import vincular_asiento
from app.modules.caja import (
    aprobacion_monetaria,
    horario,
    inventario,
    limite_efectivo,
    persona_ventanilla,
    recuento,
    reintentos,
)
from app.modules.caja import repository as repo
from app.modules.caja.repository import Fila
from app.modules.caja.schemas import (
    MAX_SERIES_BILLETES,
    AutorizacionCuadre,
    BorradorConteo,
    CajaFisica,
    CajaFisicaCrear,
    Comprobante,
    ConteoFisico,
    CuadreCaja,
    CuadreCajaCreate,
    DepositoVentanilla,
    Desglose,
    Devolucion,
    DevolucionRequest,
    Dotacion,
    Jornada,
    JornadaActual,
    JornadaOpen,
    MovimientoCaja,
    OperacionVentanilla,
    PageJornada,
    PageMovimientoCaja,
    RetiroVentanilla,
    SeriesBilletesRequest,
    SeriesRegistradas,
    SolicitudDevolucion,
    normalizar_serie,
)
from app.modules.clientes import relaciones, representacion_empresarial
from app.modules.clientes import repository as clientes_repo
from app.modules.contabilidad import cierre_diario_repository as cierre_diario
from app.modules.contabilidad import repository as contabilidad_repo
from app.modules.contabilidad.asientos import (
    OperacionContable,
    error_dia_cerrado,
    generar_asiento,
)
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.cuentas import service as cuentas_service
from app.modules.cuentas.service import (
    disponible,
)
from app.modules.organizacion.repository import bloquear_agencia
from app.modules.parametros import denominaciones_serie
from app.modules.parametros.general import valor as valor_parametro
from app.modules.parametros.general import verificar_funcion
from app.modules.parametros.service import hoy
from app.modules.transacciones import nucleo, tipos_propios
from app.modules.transacciones import repository as trx_repo
from app.modules.transacciones.contabilidad_ventanilla import DependenciasVentanilla
from app.modules.transacciones.dependencias import (
    DependenciasOperacion,
    Numeracion,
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


def _caja(fila: Fila, minimo: Decimal | None = None) -> CajaFisica:
    """Convierte una fila SQL al modelo CajaFisica."""

    return CajaFisica(
        id_caja_fisica=fila["IdCajaFisica"],
        id_agencia=fila["IdAgencia"],
        codigo_caja=fila["CodigoCaja"],
        estado=fila["Estado"],
        descripcion_estado=fila["DescripcionEstado"],
        limite_efectivo_caja=fila["LimiteEfectivoCaja"],
        monto_minimo_apertura=minimo,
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
    hoy = ahora_ecuador().date()
    minimos: dict[str, Decimal | None] = {}
    for fila in filas:
        codigo = fila["IdAgencia"].strip()
        if codigo not in minimos:
            minimos[codigo] = limite_efectivo.minimo_vigente(conn, hoy, codigo)
    return [_caja(fila, minimos[fila["IdAgencia"].strip()]) for fila in filas]


def crear_caja_fisica(
    conn: Connection, datos: CajaFisicaCrear, actor: Actor, contexto: ContextoAuditoria
) -> CajaFisica:
    """Registra el alta y su evento en una sola transacción."""
    if "ADMIN" not in actor.roles:
        raise problema(403, "SIN_PERMISO", "Solo ADMIN puede crear cajas físicas.")
    if not datos.estado and datos.descripcion_estado is None:
        raise problema(
            422, "MOTIVO_REQUERIDO", "Indique la descripción de la caja inactiva."
        )
    try:
        with conn.begin():
            agencia = bloquear_agencia(conn, datos.id_agencia)
            if agencia is None:
                raise problema(404, "AGENCIA_NO_ENCONTRADA", "La agencia no existe.")
            if agencia["estado"] != "A":
                raise problema(409, "AGENCIA_INACTIVA", "La agencia debe estar activa.")
            minimo = limite_efectivo.minimo_vigente(
                conn, ahora_ecuador().date(), datos.id_agencia
            )
            fila = repo.insertar_caja_fisica(
                conn,
                datos.id_agencia,
                datos.codigo_caja.upper(),
                datos.estado,
                datos.descripcion_estado,
            )
            caja = _caja(fila, minimo)
            encolar(
                conn,
                "CAJ_CAJA_CREADA",
                actor,
                None,
                datos.id_agencia,
                contexto,
                cambios={
                    "despues": {
                        "codigoCaja": caja.codigo_caja,
                        "estado": caja.estado,
                        "descripcionEstado": caja.descripcion_estado,
                    }
                },
                tabla="Caja.CajaFisica",
                objetivo=str(caja.id_caja_fisica),
            )
    except IntegrityError as error:
        if "UQ_CajaFisica_Agencia_Codigo" in str(error.orig):
            raise problema(
                409,
                "CODIGO_CAJA_DUPLICADO",
                "Ya existe una caja con ese código en la agencia.",
            ) from None
        raise
    return caja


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
    # PAR-I06: quien llega por encargo entra como supervisor de su propia agencia
    if "SUPERVISOR" in permitidos and reemplazo.usadas(usuario):
        roles = {"SUPERVISOR"}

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
    reemplazo.para_leer(usuario, reemplazo.VER_JORNADA)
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
                tipo_transaccion=f["TipoTransaccion"],
                tipo_operacion=f["TipoOperacion"],
                estado_transaccion=f["EstadoTransaccion"],
                id_transaccion_relacionada=f["IdTransaccionRelacionada"],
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
    reemplazo.para_leer(usuario, reemplazo.VER_CUADRE)
    jornada_visible(
        conn,
        usuario,
        id_interno,
        id_jornada,
        ("CAJERO", "SUPERVISOR", "CONTADOR", "ADMIN"),
    )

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

            if not repo.agencia_activa(conn, caja["IdAgencia"].strip()):
                raise problema(
                    409, "AGENCIA_NO_ACTIVA", "La agencia de la caja no está activa."
                )

            # E1-04 es la única fuente de la asignación: la agencia principal vigente
            # del cajero debe ser la de la caja (Caja.CajerosAsignadosAgencia es historia).
            principal = agencias_repository.principal_institucional(
                conn_seguridad, id_cajero
            )
            if principal != caja["IdAgencia"].strip():
                raise problema(
                    409,
                    "CAJERO_NO_ASIGNADO_A_AGENCIA",
                    "La caja no pertenece a su agencia principal vigente."
                    if principal
                    else "No tiene una agencia principal vigente asignada.",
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

            limite = caja["LimiteEfectivoCaja"]
            if caja["RequiereLimiteApertura"] and (limite is None or limite <= 0):
                raise problema(
                    409,
                    "LIMITE_CAJA_PENDIENTE",
                    "La caja requiere un límite de efectivo aprobado.",
                )

            # El bloqueo dura hasta el commit: el cierre del día (E4-06) no puede
            # empezar entre esta comprobación y la apertura.
            ahora = ahora_ecuador()
            id_fecha = fecha_contable(conn, ahora)
            if cierre_diario.bloquear_dia(conn, id_fecha) is not None:
                raise error_dia_cerrado()
            dia = contabilidad_repo.obtener_por_id(conn, id_fecha)
            if dia is None or not contabilidad_repo.periodo_abierto(conn, dia["fecha"]):
                raise problema(
                    409, "PERIODO_CERRADO", "El período contable no está abierto."
                )
            horario.exigir(conn, caja["IdAgencia"], ahora)
            minimo = limite_efectivo.minimo_vigente(
                conn, ahora.date(), caja["IdAgencia"].strip()
            )
            if limite is not None and minimo is not None and limite < minimo:
                raise problema(
                    409,
                    "LIMITE_CAJA_INSUFICIENTE",
                    "El límite es inferior al mínimo de apertura.",
                )

            if limite is not None and datos.dinero_inicial > limite:
                raise problema(
                    409,
                    "LIMITE_CAJA_EXCEDIDO",
                    "El dinero inicial supera el límite de la caja.",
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
) -> JornadaActual:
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
    jornada = _jornada(fila)
    return JornadaActual(
        **jornada.model_dump(),
        monto_minimo_apertura=limite_efectivo.minimo_vigente(
            conn, ahora_ecuador().date(), jornada.id_agencia
        ),
    )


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


def monto_de_desglose(
    conn: Connection, desglose: list[Desglose], *, solo_activas: bool = False
) -> Decimal:
    """Suma valor facial x cantidad; 422 si alguna denominación no existe (o, con
    `solo_activas`, no está activa en el catálogo)."""
    valores = repo.valores_denominaciones(
        conn,
        [d.id_denominacion for d in desglose],
        solo_activas=solo_activas,
    )

    if len(valores) != len(desglose):
        raise problema(
            422,
            "DENOMINACION_NO_ENCONTRADA",
            "Una denominación no existe o no está activa.",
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


def totales_cuadre_jornada(conn: Connection, id_jornada: int) -> Fila:
    """Expone los totales calculados del cuadre para reutilización en reportes."""
    return _totales(conn, id_jornada)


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


def borrador_conteo(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: BorradorConteo | None = None,
) -> BorradorConteo | None:
    actor = exigir_id_interno(id_interno)
    with conn.begin():
        jornada = jornada_bloqueada(conn, id_jornada)
        verificar_alcance(usuario, actor, jornada, ("CAJERO",))
        cuadre = repo.obtener_cuadre_de_jornada(conn, id_jornada, bloquear=True)
        if cuadre is None:
            raise cuadre_no_encontrado()
        if datos is None:
            guardado = cuadre["BorradorConteo"]
            return BorradorConteo.model_validate_json(guardado) if guardado else None
        totales = _totales(conn, id_jornada)
        if jornada["Estado"] != "ABIERTA" or (
            cuadre["IdAutorizadoPor"] is not None and recuento.vigente(totales, cuadre)
        ):
            raise problema(
                409,
                "BORRADOR_CONTEO_NO_EDITABLE",
                "El cuadre ya se autorizó o la jornada no está abierta.",
            )
        recuento.exigir_sin_devolucion_final(conn, id_jornada, totales)
        monto_de_desglose(conn, datos.desglose)
        conn.execute(
            text("""
            UPDATE Caja.CuadreCaja SET BorradorConteo=:datos WHERE IdCuadreCaja=:id
        """),
            {"datos": datos.model_dump_json(), "id": cuadre["IdCuadreCaja"]},
        )
        return datos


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
        actor = exigir_id_interno(id_interno)

        with conn.begin():
            jornada = jornada_bloqueada(conn, id_jornada)

            verificar_alcance(
                usuario,
                actor,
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

            totales = _totales(conn, id_jornada)
            if cuadre["IdAutorizadoPor"] is not None and recuento.vigente(
                totales, cuadre
            ):
                raise problema(
                    409,
                    "CUADRE_YA_CERRADO",
                    "El cuadre ya fue cerrado.",
                )
            recuento.exigir_sin_devolucion_final(conn, id_jornada, totales)

            fisico = decimal(datos.saldo_final_fisico)
            trazada = inventario.existe(conn, id_jornada)
            # El borrador exige al menos una pieza: no puede expresar un conteo en cero.
            guardado = cuadre.get("BorradorConteo") if fisico else None
            desglose = (
                BorradorConteo.model_validate_json(guardado).desglose
                if guardado
                else None
            )
            if desglose and monto_de_desglose(conn, desglose) != fisico:
                # Con inventario el desglose es obligatorio: el mismo código que sin
                # borrador permite al cliente reemplazarlo y repetir el conteo.
                if trazada:
                    raise problema(
                        422,
                        "DESGLOSE_REQUERIDO",
                        "El borrador no coincide con el total. Guarde el desglose actual.",
                    )
                raise problema(
                    422,
                    "CONTEO_NO_COINCIDE_CON_BORRADOR",
                    "El total debe coincidir con el borrador por denominación.",
                )

            diferencia = fisico - saldo_esperado(totales)
            cambios: dict[str, Any] = {"conteo": str(fisico)}
            if cuadre["IdAutorizadoPor"] is not None:
                cambios["conteoInvalidado"] = recuento.invalidar(
                    conn,
                    id_jornada,
                    cuadre,
                    actor,
                    "Movimientos posteriores al conteo autorizado",
                )
            elif cuadre["SaldoFinalFisico"] is not None:
                cambios["conteoAnterior"] = {
                    "conteo": str(cuadre["SaldoFinalFisico"]),
                    "diferencia": str(cuadre["DiferenciaDinero"]),
                    "piezas": inventario.conteo_confirmado(conn, id_jornada)
                    if trazada
                    else None,
                }
            if desglose:
                cambios["piezas"] = {
                    str(p.id_denominacion): p.cantidad for p in desglose
                }
            if trazada:
                inventario.confirmar_conteo(conn, id_jornada, desglose, fisico)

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

            registro.confirmar(conn, cambios=cambios)
            return _recargar_cuadre(
                conn,
                cuadre["IdCuadreCaja"],
            )


# --- CAJ-15: devolución a bóveda ----------


def _datos_devolucion(datos: DevolucionRequest, custodio: int) -> str:
    return datos.model_copy(
        update={
            "autorizado_por": custodio,
            "desglose": sorted(datos.desglose, key=lambda pieza: pieza.id_denominacion),
        }
    ).model_dump_json()


def _solicitud_devolucion(fila: Fila) -> SolicitudDevolucion:
    resultado = fila["Resultado"]
    return SolicitudDevolucion(
        clave=fila["Clave"],
        solicitado_por=fila["SolicitadoPor"],
        autorizado_por=fila["AutorizadoPor"],
        datos=DevolucionRequest.model_validate_json(fila["Datos"]),
        cancelada=bool(fila["Cancelada"]),
        monto=fila["Monto"],
        resultado=Devolucion.model_validate_json(resultado) if resultado else None,
    )


def solicitar_devolucion(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: DevolucionRequest,
    clave: str,
    ip: str,
) -> SolicitudDevolucion:
    actor = exigir_id_interno(id_interno)
    with (
        auditar(
            "REGISTRAR_DEVOLUCION",
            "Caja.SolicitudDevolucion",
            usuario,
            ip,
            f"jornada={id_jornada} fase=solicitud",
            solo_fallos=True,
        ) as registro,
        conn.begin(),
    ):
        jornada = jornada_bloqueada(conn, id_jornada)
        verificar_alcance(usuario, actor, jornada, ("CAJERO",))
        custodio = datos.autorizado_por
        if custodio is None or not repo.autorizadores_dotacion(
            jornada["IdAgencia"].strip(), actor, custodio
        ):
            raise problema(
                403,
                "CUSTODIO_NO_HABILITADO",
                "Seleccione un custodio distinto y habilitado en la agencia.",
            )
        contenido = _datos_devolucion(datos, custodio)
        previa = repo.obtener_solicitud_devolucion(conn, id_jornada, clave)
        if previa is not None:
            if previa["SolicitadoPor"] != actor or previa["Datos"] != contenido:
                raise problema(
                    409,
                    "CLAVE_IDEMPOTENCIA_REUTILIZADA",
                    "La clave ya corresponde a otra solicitud.",
                )
            return _solicitud_devolucion(previa)
        if jornada["Estado"] != "ABIERTA":
            raise problema(409, "JORNADA_NO_ABIERTA", "La jornada no está abierta.")
        if datos.id_cuadre_caja is None:
            repo.exigir_jornada_en_dia_contable(conn, jornada)
        monto = monto_de_desglose(conn, datos.desglose)
        repo.insertar_solicitud_devolucion(
            conn, id_jornada, clave, actor, custodio, contenido, monto
        )
        registro.confirmar(
            conn,
            id_objetivo=str(id_jornada),
            cambios={
                "fase": "SOLICITADA",
                "clave": clave,
                "solicitadoPor": actor,
                "autorizadoPor": custodio,
            },
        )
        return SolicitudDevolucion(
            clave=clave,
            solicitado_por=actor,
            autorizado_por=custodio,
            datos=DevolucionRequest.model_validate_json(contenido),
            monto=monto,
        )


def consultar_solicitudes_devolucion(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
) -> list[SolicitudDevolucion]:
    actor = exigir_id_interno(id_interno)
    reemplazo.para_leer(usuario, reemplazo.VER_DEVOLUCIONES)
    jornada = repo.obtener_jornada(conn, id_jornada)
    if jornada is None:
        raise jornada_no_encontrada()
    verificar_alcance(usuario, actor, jornada, ("CAJERO", "SUPERVISOR", "ADMIN"))
    # PAR-I06: el reemplazo ve además lo asignado al jefe que sustituye
    custodios = [
        actor,
        *(
            d.delegante.id_interno
            for d in reemplazo.jefes(usuario, reemplazo.VER_DEVOLUCIONES)
        ),
    ]
    filas = {
        fila["Clave"]: fila
        for custodio in custodios
        for fila in repo.solicitudes_devolucion(conn, id_jornada, custodio)
    }
    return [_solicitud_devolucion(fila) for _, fila in sorted(filas.items())]


def cancelar_solicitud_devolucion(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    clave: str,
    ip: str,
) -> None:
    actor = exigir_id_interno(id_interno)
    with (
        auditar(
            "REGISTRAR_DEVOLUCION",
            "Caja.SolicitudDevolucion",
            usuario,
            ip,
            f"jornada={id_jornada} fase=cancelacion",
        ) as registro,
        conn.begin(),
    ):
        jornada = jornada_bloqueada(conn, id_jornada)
        verificar_alcance(usuario, actor, jornada, ("CAJERO",))
        solicitud = repo.obtener_solicitud_devolucion(conn, id_jornada, clave)
        if solicitud is None or solicitud["SolicitadoPor"] != actor:
            raise problema(
                404,
                "SOLICITUD_DEVOLUCION_NO_ENCONTRADA",
                "No existe la solicitud de devolución.",
            )
        if solicitud["Resultado"] is not None:
            raise problema(
                409, "DEVOLUCION_YA_CONFIRMADA", "La devolución ya se confirmó."
            )
        repo.cancelar_solicitud_devolucion(conn, id_jornada, clave)
        registro.confirmar(
            conn,
            id_objetivo=str(id_jornada),
            cambios={"fase": "CANCELADA", "clave": clave},
        )


def registrar_devolucion(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: DevolucionRequest,
    ip: str,
    clave: str | None = None,
) -> Devolucion:
    """Registra una devolución de efectivo a bóveda."""
    parcial = datos.id_cuadre_caja is None
    with auditar(
        "REGISTRAR_DEVOLUCION",
        "Caja.DevolucionesCaja",
        usuario,
        ip,
        f"jornada={id_jornada} cuadre={datos.id_cuadre_caja}"
        f" boveda={datos.id_boveda_destino}",
        solo_fallos=True,
    ) as registro:
        actor = exigir_id_interno(id_interno)

        reemplazo.jefes(usuario, reemplazo.CONFIRMAR_DEVOLUCION)
        with conn.begin():
            jornada = jornada_bloqueada(conn, id_jornada)

            verificar_alcance(usuario, actor, jornada, ("SUPERVISOR", "ADMIN"))
            if clave is None:
                raise problema(
                    422,
                    "CLAVE_IDEMPOTENCIA_REQUERIDA",
                    "La confirmación requiere Idempotency-Key.",
                )
            solicitud = repo.obtener_solicitud_devolucion(conn, id_jornada, clave)
            if solicitud is None:
                raise problema(
                    409,
                    "SOLICITUD_DEVOLUCION_REQUERIDA",
                    "El cajero debe solicitar la devolución primero.",
                )
            # PAR-I06: el reemplazo confirma lo asignado al jefe que sustituye
            asignado = actor
            if solicitud["AutorizadoPor"] != actor:
                encargo = reemplazo.de(
                    usuario,
                    solicitud["AutorizadoPor"],
                    reemplazo.CONFIRMAR_DEVOLUCION,
                )
                if encargo is not None:
                    reemplazo.usar(usuario, [encargo])
                    asignado = solicitud["AutorizadoPor"]
            # Nadie confirma su propia devolución, tampoco por encargo
            validar_custodia("SUPERVISOR", actor, actor, jornada["IdUsuario"])
            reemplazo.exigir_ajeno(usuario, [jornada["IdUsuario"]])
            if (
                solicitud["SolicitadoPor"] != jornada["IdUsuario"]
                or solicitud["AutorizadoPor"] != asignado
                or not repo.autorizadores_dotacion(
                    jornada["IdAgencia"].strip(), jornada["IdUsuario"], asignado
                )
            ):
                raise problema(
                    403,
                    "CUSTODIO_NO_HABILITADO",
                    "La sesión no corresponde al custodio habilitado de la solicitud.",
                )
            autorizado = (
                asignado if datos.autorizado_por is None else datos.autorizado_por
            )
            validar_custodia("SUPERVISOR", asignado, autorizado, jornada["IdUsuario"])
            if solicitud["Datos"] != _datos_devolucion(datos, autorizado):
                raise problema(
                    409,
                    "SOLICITUD_DEVOLUCION_NO_COINCIDE",
                    "El cuerpo no coincide con la solicitud del cajero.",
                )
            if solicitud["Cancelada"]:
                raise problema(
                    409,
                    "SOLICITUD_DEVOLUCION_CANCELADA",
                    "La solicitud fue cancelada por el cajero.",
                )
            if solicitud["Resultado"] is not None:
                return Devolucion.model_validate_json(solicitud["Resultado"])
            if jornada["Estado"] != "ABIERTA":
                raise problema(409, "JORNADA_NO_ABIERTA", "La jornada no está abierta.")

            if monto_de_desglose(conn, datos.desglose) != solicitud["Monto"]:
                raise problema(
                    409,
                    "SOLICITUD_DEVOLUCION_NO_COINCIDE",
                    "Cambió el valor del desglose solicitado.",
                )
            desglose = desglose_json(
                sorted(datos.desglose, key=lambda pieza: pieza.id_denominacion)
            )
            # Recibe en bóveda quien actúa, no el delegante
            autorizado = actor
            huella = None
            if parcial:
                if inventario.existe(conn, id_jornada):
                    inventario.validar_egreso(conn, id_jornada, datos.desglose)
                huella = hashlib.sha256(
                    json.dumps(
                        [actor, datos.id_boveda_destino, desglose, datos.observacion],
                        ensure_ascii=False,
                    ).encode()
                ).digest()
                salida = repo.registrar_devolucion(
                    conn,
                    id_jornada,
                    None,
                    datos.id_boveda_destino,
                    actor,
                    desglose,
                    datos.observacion,
                    clave,
                    huella,
                )
            else:
                cuadre = repo.obtener_cuadre_de_jornada(conn, id_jornada, bloquear=True)
                if cuadre is None:
                    raise problema(
                        409, "CUADRE_NO_GENERADO", "La jornada aún no tiene cuadre."
                    )
                if cuadre["IdCuadreCaja"] != datos.id_cuadre_caja:
                    raise problema(
                        422,
                        "CUADRE_NO_CORRESPONDE",
                        "El cuadre no pertenece a la jornada.",
                    )
                exigir_conteo_vigente(conn, id_jornada, cuadre)
                if (
                    cuadre["SaldoFinalFisico"] is not None
                    and decimal(cuadre["DiferenciaDinero"])
                    and cuadre["IdAutorizadoPor"] is None
                ):
                    raise problema(
                        409,
                        "CUADRE_NO_AUTORIZADO",
                        "La diferencia requiere autorización.",
                    )
                if inventario.existe(conn, id_jornada):
                    inventario.validar_devolucion_final(
                        conn, id_jornada, datos.desglose
                    )
                salida = repo.registrar_devolucion(
                    conn,
                    id_jornada,
                    datos.id_cuadre_caja,
                    datos.id_boveda_destino,
                    autorizado,
                    desglose,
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

            if decimal(fila["Monto"]) != solicitud["Monto"]:
                raise problema(
                    409,
                    "SOLICITUD_DEVOLUCION_NO_COINCIDE",
                    "Cambió el monto de la devolución.",
                )
            id_asiento = fila.get("IdAsientoContable")
            if not salida.get("Repetida"):
                id_asiento = generar_asiento(
                    conn,
                    OperacionContable(
                        codigo_plantilla="DEV_CAJA",
                        clave_evento=f"DEVOLUCION_CAJA:{id_devolucion}",
                        id_agencia=jornada["IdAgencia"].strip(),
                        id_fecha_contable=fila["IdFechaContable"],
                        id_usuario=actor,
                        fecha_hora=ahora_ecuador(),
                        importes={"PRINCIPAL": decimal(fila["Monto"])},
                    ),
                )
                vincular_asiento(conn, id_movimiento, id_asiento)
                repo.vincular_asiento_devolucion(conn, id_devolucion, id_asiento)
                registro.confirmar(
                    conn,
                    objetivo="Boveda.MovimientoBoveda",
                    id_objetivo=str(id_movimiento),
                    cambios={
                        "idDevolucionCaja": id_devolucion,
                        "idAsientoContable": id_asiento,
                    },
                )
            resultado = Devolucion(
                id_devolucion_caja=fila["IdDevolucionCaja"],
                id_jornada_caja=fila["IdJornadaCaja"],
                id_cuadre_caja=fila["IdCuadreCaja"],
                id_boveda_destino=fila["IdBovedaDestino"],
                monto=fila["Monto"],
                id_movimiento_boveda=fila["IdMovimientoBoveda"],
                id_asiento_contable=id_asiento,
                supera_limite_maximo=bool(salida["SuperaLimiteMaximo"]),
            )
            repo.completar_solicitud_devolucion(
                conn, id_jornada, clave, resultado.model_dump_json()
            )
            return resultado


# --- CAJ-17: autorización del cuadre ----------


def exigir_conteo_vigente(conn: Connection, id_jornada: int, cuadre: Fila) -> Decimal:
    """409 si los totales cambiaron después del último conteo físico.

    Devuelve lo entregado a bóveda en la devolución final, que no cuenta como cambio.
    """
    totales = _totales(conn, id_jornada)
    devuelto = decimal(totales.get("TotalDevolucionFinal", 0))
    if not recuento.vigente(totales, cuadre):
        raise problema(
            409,
            "CUADRE_DESACTUALIZADO",
            "Hubo movimientos después del conteo; registre el conteo otra vez.",
        )
    return devuelto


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
                ("SUPERVISOR", "ADMIN"),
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
                actor if datos.autorizado_por is None else datos.autorizado_por,
                cuadre["IdUsuario"],
            )
            reemplazo.exigir_ajeno(usuario, [cuadre["IdUsuario"]])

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

            diferencia = decimal(cuadre["DiferenciaDinero"])
            cambios = {"idAutorizadoPor": actor}
            if diferencia:
                plantilla = "CAJA_FALTANTE" if diferencia < 0 else "CAJA_SOBRANTE"
                clave, _ = recuento.asiento_diferencia(conn, cuadre["IdCuadreCaja"])
                cambios["idAsientoContable"] = generar_asiento(
                    conn,
                    OperacionContable(
                        codigo_plantilla=plantilla,
                        clave_evento=clave,
                        id_agencia=jornada["IdAgencia"].strip(),
                        id_fecha_contable=cuadre["IdFechaContable"],
                        id_usuario=actor,
                        fecha_hora=ahora_ecuador(),
                        importes={"DIFERENCIA": abs(diferencia)},
                    ),
                )
            registro.confirmar(conn, cambios=cambios)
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
            devuelto = exigir_conteo_vigente(conn, id_jornada, cuadre)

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

            if devuelto != decimal(cuadre["SaldoFinalFisico"]):
                raise problema(
                    409,
                    "EFECTIVO_NO_DEVUELTO",
                    "Debe devolver a bóveda todo el efectivo contado antes de cerrar.",
                )

            if repo.solicitudes_devolucion(conn, id_jornada, actor):
                raise problema(
                    409,
                    "DEVOLUCIONES_PENDIENTES",
                    "Hay solicitudes de devolución pendientes.",
                )

            # Registrar el cierre.
            if inventario.existe(conn, id_jornada):
                inventario.validar_cierre(conn, id_jornada)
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
# y si afecta saldo se leen de esa tabla; el evento es REGISTRAR_<CODIGO> salvo que su
# historia defina otro en _EVENTO_VENTANILLA (catálogo Auditoria.TipoEvento; la prueba del
# catálogo lo exige para cada valor).
TipoVentanilla = Literal[
    "Deposito", "Retiro", "Aporte_Certificado", "Redencion_Certificado"
]
# Bandera institucional de cada tipo (Parametros.Parametro, por agencia).
FUNCION_VENTANILLA: dict[str, str] = {
    "Deposito": "FUNCION_CAJA_DEPOSITO",
    "Retiro": "FUNCION_CAJA_RETIRO",
    "Aporte_Certificado": "FUNCION_CAJA_APORTE",
    "Redencion_Certificado": "FUNCION_CAJA_PAGO_REDENCION",
}
# Tipos que ingresan efectivo a la caja y acreditan la cuenta: su comprobante no
# muestra saldo (E7-07) y exigen desglose.
INGRESOS_VENTANILLA = frozenset({"Deposito", "Aporte_Certificado"})
# Eventos definidos por la historia (E7-10 #406).
_EVENTO_VENTANILLA: dict[str, str] = {
    "Aporte_Certificado": "CAJ_APORTE",
    "Redencion_Certificado": "CAJ_PAGO_REDENCION",
}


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

    # Depósitos y retiros: todas las denominaciones activas del catálogo, ninguna lista
    # propia de ventanilla.
    if monto_de_desglose(conn, datos.desglose, solo_activas=True) != datos.monto:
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
            if fila["TipoTransaccion"] in INGRESOS_VENTANILLA
            else disponible(conn, fila["IdCuenta"])
        ),
        denominaciones=denominaciones,
        fecha_hora_sistema=fila["FechaHoraSistema"],
        numero_autorizacion=fila["NumeroAutorizacion"],
    )


def _validar_repeticion(previa: Fila, id_jornada: int, id_cajero: int) -> None:
    """Un reintento debe venir de la misma jornada y del mismo cajero.

    Tipo, cuenta y monto los compara el núcleo; el resto del cuerpo, la huella.
    """
    if previa["IdJornadaCaja"] != id_jornada or previa["CreadoPor"] != id_cajero:
        raise problema(
            409,
            "REGISTRO_UNICO_REUTILIZADO",
            "El registroUnico ya se usó en otra operación.",
        )


def _puede_depositar_como_autorizado(
    conn: Connection, cuenta: Fila, id_titular: int | None, presentante: int
) -> bool:
    """Titular o autorizado vigente según E6-01 (`listar_autorizados`), y cliente Activo.

    No se reconstruye la regla de autorizados: se consume el servicio existente con la
    agencia de la propia cuenta (el depósito puede hacerse en otra agencia).
    """
    cliente = clientes_repo.bloquear_cliente(conn, presentante)
    if cliente is None or cliente.get("estado") != "Activo":
        return False
    if presentante == id_titular:
        return True
    autorizados = cuentas_service.listar_autorizados(
        conn, int(cuenta["IdCuenta"]), str(cuenta["IdAgencia"]).strip()
    )
    return any(
        a.id_cliente_autorizado == presentante and a.vigente for a in autorizados
    )


def _puede_retirar(
    conn: Connection, cuenta: Fila, id_titular: int | None, presentante: int
) -> bool:
    """La operabilidad de la cuenta no acredita a quien presenta el retiro."""
    if id_titular is None:
        return False
    titular = clientes_repo.bloquear_cliente(conn, id_titular)
    if not titular or titular["estado"] != "Activo":
        return False
    fecha = hoy()
    tipo = titular["tipo_cliente"]
    nacimiento = titular["fecha_nacimiento"]
    if tipo not in {"Natural", "Juridico"} or (
        tipo == "Natural" and nacimiento is None
    ):
        return False
    rol = cuentas_service.rol_para_apertura(conn, tipo, nacimiento, fecha)
    if presentante == id_titular:
        if rol == "Tutor":
            # Conservar MENOR_SIN_TUTOR cuando la cuenta ya falla en E6.
            nucleo.verificar_operable(conn, cuenta["IdCuenta"], "D", "VENT")
        return rol is None

    version = relacion = None
    if rol == "RepresentanteLegal":
        regla = representacion_empresarial.regla_empresarial_vigente(
            conn, id_titular, fecha
        )
        if regla is not None:
            version, minimo = regla
            # El contrato solo acredita un presentante. La aprobación interna
            # de un supervisor no constituye una segunda firma del cliente.
            if minimo != 1:
                return False
    if rol is not None and version is None:
        vinculo = relaciones.relacion_vigente(conn, id_titular, rol, fecha)
        if not vinculo or vinculo["IdClienteRelacionado"] != presentante:
            return False
        relacion = vinculo["IdRelacion"]

    autorizados = cuentas_service.listar_autorizados(
        conn, int(cuenta["IdCuenta"]), str(cuenta["IdAgencia"]).strip()
    )
    if not any(
        a.id_cliente_autorizado == presentante
        and a.vigente
        and a.rol == (rol or "Firmante")
        for a in autorizados
    ):
        return False
    if version is not None:
        representacion_empresarial.validar_firmante_apertura(
            conn, version, presentante, fecha
        )
    elif rol is None:
        relaciones.validar_persona_relacionada(conn, presentante, fecha)
    return repo.autorizacion_retiro_vigente(
        conn,
        cuenta["IdCuenta"],
        presentante,
        rol or "Firmante",
        fecha,
        relacion,
        version,
    )


def _excedente_efectivo(
    conn: Connection, jornada: Fila, id_jornada: int
) -> Decimal | None:
    """Monto sobre el límite de efectivo de la ventanilla, ya incluido el depósito."""
    limite = repo.limite_efectivo_caja(conn, jornada["IdCajaFisica"])
    if limite is None:
        return None
    exceso = saldo_esperado(_totales(conn, id_jornada)) - decimal(limite)
    return exceso if exceso > 0 else None


PARAMETRO_SERIES = "CAJ_SERIES_DENOMINACIONES"


def _denominaciones_con_serie(
    conn: Connection, desglose: list[Desglose] | None, fecha: date, agencia: str
) -> list[int] | None:
    """Denominaciones del desglose cuyos billetes exigen registrar la serie.

    Sin valor vigente del parámetro la institución no exige series: no se indica nada.
    Cada valor de la lista debe ser un billete activo de `Catalogo.Denominacion`; si no,
    la configuración es inconsistente y se falla cerrado (mismo criterio que el SQL).
    """
    if not desglose:
        return None
    try:
        exigidos = valor_parametro(conn, PARAMETRO_SERIES, fecha, agencia)
    except HTTPException as error:
        if error.status_code != 404:
            raise
        return None
    try:
        faciales = denominaciones_serie.leer(exigidos)
    except ValueError:
        raise problema(
            503, "CONFIGURACION_INCOMPLETA", "La lista de series es inválida."
        ) from None
    billetes = denominaciones_serie.billetes_activos(conn, faciales)
    if len(billetes) != len(faciales):
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "La lista de series incluye valores que no son billetes activos.",
        )
    return sorted({d.id_denominacion for d in desglose} & billetes.keys()) or None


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


class AdaptadorVentanilla(nucleo.AdaptadorCanal[Comprobante, nucleo.P]):
    """Reglas de ventanilla sobre el núcleo E7-01.

    Propias del canal: jornada abierta del cajero, desglose de efectivo, persona presente
    (depositante o presentante con documento), efectivo de la caja, comprobante y solicitud
    de segunda persona (E7-06). Todo lo demás lo decide `nucleo.ejecutar_operacion`.
    """

    codigo_canal = "VENT"
    # D10: apagar una bandera de ventanilla no impide recuperar lo ya registrado.
    repite_con_funcion_apagada = True
    codigos_rechazo = (
        frozenset(
            {
                "DESGLOSE_REQUERIDO",
                "DESGLOSE_NO_COINCIDE_CON_MONTO",
                "LIMITE_SERIES_SUPERADO",
            }
        )
        | persona_ventanilla.CODIGOS_RECHAZO
    )

    def __init__(
        self,
        deps: DependenciasOperacion,
        usuario: Usuario,
        cajero: int,
        id_jornada: int,
        datos: OperacionVentanilla,
        tipo: TipoVentanilla,
        huella: bytes,
        ip: str,
    ) -> None:
        super().__init__(deps)
        self.usuario = usuario
        self.cajero = cajero
        self.id_jornada = id_jornada
        self.datos = datos
        self.tipo: TipoVentanilla = tipo
        self.huella = huella
        self.ip = ip
        self.jornada: Fila | None = None
        self.ingreso = tipo in INGRESOS_VENTANILLA
        self.persona: persona_ventanilla.PersonaVentanilla | None = None
        self.fecha_hora: datetime | None = None
        self.denominaciones_con_serie: list[int] | None = None
        self.prevalidacion = False
        self.tipo_propio: tipos_propios.TipoPropio | None = None

    def evento(self, tipo: str) -> str:
        return _EVENTO_VENTANILLA.get(tipo) or super().evento(tipo)

    def detalle(self) -> str:
        return (
            f"jornada={self.id_jornada} cuenta={self.datos.id_cuenta}"
            f" registroUnico={self.datos.registro_unico}"
        )

    def _piezas(self) -> list[SeriesBilletesRequest]:
        if isinstance(self.datos, DepositoVentanilla):
            return self.datos.piezas
        return []

    def _agencia_actual(self) -> str:
        return self.agencia or exigir_agencia(self.usuario)

    def preparar(self, conn: Connection, fecha_hora: datetime) -> None:
        self.fecha_hora = fecha_hora
        verificar_funcion(
            conn,
            FUNCION_VENTANILLA[self.tipo],
            fecha_hora.date(),
            self.usuario.agencia(),
        )

    def resolver_canal(self, conn: Connection, canal: int) -> int:
        if isinstance(self.deps, DependenciasVentanilla):
            self.deps = self.deps.con_canal(conn)
            return self.deps.id_canal_ventanilla
        return canal

    def fijar_agencia(self, conn: Connection, jornada: Fila) -> None:
        """Agencia de la jornada y, desde ella, el país de origen del catálogo."""
        self.jornada = jornada
        self.agencia = str(jornada["IdAgencia"]).strip()
        if self.tipo in ("Deposito", "Retiro") and self.agencia != exigir_agencia(
            self.usuario
        ):
            raise jornada_no_encontrada()
        if isinstance(self.deps, DependenciasVentanilla):
            self.deps = self.deps.con_pais(conn, self.agencia)

    def validar_repeticion(self, conn: Connection, previa: Fila) -> None:
        if self._agencia_actual() != str(previa["IdAgencia"] or "").strip():
            raise problema(
                409,
                "REGISTRO_UNICO_REUTILIZADO",
                "El registroUnico ya se usó en otra operación.",
            )
        _validar_repeticion(previa, self.id_jornada, self.cajero)

    def _codigo_tipo_propio(self) -> str | None:
        if isinstance(self.datos, DepositoVentanilla | RetiroVentanilla):
            return self.datos.codigo_tipo_propio
        return None

    def _con_tipo_propio(self, comprobante: Comprobante) -> Comprobante:
        if self.tipo_propio is None:
            return comprobante
        return comprobante.model_copy(
            update={"nombre_tipo_propio": self.tipo_propio.nombre}
        )

    def resultado_previo(self, conn: Connection, previa: Fila) -> Comprobante:
        if self._codigo_tipo_propio() is not None:
            self.tipo_propio = tipos_propios.de_transaccion(
                conn, previa["IdTransaccion"]
            )
        return self._con_tipo_propio(
            _comprobante(conn, previa, None, "Repetición idempotente")
        )

    def leer_resultado(self, contenido: str) -> Comprobante:
        return Comprobante.model_validate_json(contenido)

    def escribir_resultado(self, resultado: Comprobante) -> str:
        return resultado.model_dump_json(round_trip=True)

    def recuperar_sin_fila(self, conn: Connection) -> nucleo.P | None:
        reintentos.recuperar_sin_cuenta(
            conn,
            self.datos.registro_unico,
            self.huella,
            self._agencia_actual(),
            self.id_jornada,
            self.cajero,
            self.tipo,
        )

    def bloquear_contexto(
        self, conn: Connection, peticion: nucleo.Peticion, *, prevalidacion: bool
    ) -> HTTPException | None:
        self.prevalidacion = prevalidacion
        jornada = jornada_bloqueada(conn, self.id_jornada)
        verificar_alcance(self.usuario, self.cajero, jornada, ("CAJERO",))
        if jornada["Estado"] == "ABIERTA":
            repo.exigir_jornada_en_dia_contable(conn, jornada, self.fecha_hora)
        self.fijar_agencia(conn, jornada)
        aprobada = peticion.id_solicitud_aprobada is not None
        if not prevalidacion and not aprobada and self.usuario.id_organizacion:
            aprobacion_monetaria.recuperar_pendiente(
                self.usuario,
                self.id_jornada,
                self.datos,
                self.tipo,
                self.cajero,
                self.agencia,
            )
        error = _error_jornada_ventanilla(conn, jornada, self.id_jornada)
        if error is not None and prevalidacion:
            raise error
        return error

    def validar_efectivo(self, conn: Connection, ingreso: bool) -> None:
        _validar_desglose(conn, self.datos, obligatorio=ingreso)
        if not ingreso and inventario.existe(conn, self.id_jornada):
            inventario.validar_egreso(conn, self.id_jornada, self.datos.desglose)

    def validar(
        self, conn: Connection, peticion: nucleo.Peticion, ingreso: bool
    ) -> None:
        if self.fecha_hora is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        self.ingreso = ingreso
        codigo = self._codigo_tipo_propio()
        if codigo is not None:
            if peticion.id_canal is None:
                raise RuntimeError("Estado interno incompleto de la operación.")
            self.tipo_propio = tipos_propios.exigir_utilizable(
                conn, codigo, self.tipo, peticion.id_canal, self.datos.id_cuenta
            )
        self.validar_efectivo(conn, ingreso)
        if ingreso:
            self.denominaciones_con_serie = _denominaciones_con_serie(
                conn, self.datos.desglose, self.fecha_hora.date(), self.agencia
            )
            if self.denominaciones_con_serie and any(
                pieza.id_denominacion in self.denominaciones_con_serie
                and pieza.cantidad > MAX_SERIES_BILLETES
                for pieza in self.datos.desglose or ()
            ):
                raise problema(
                    422,
                    "LIMITE_SERIES_SUPERADO",
                    f"El depósito admite hasta {MAX_SERIES_BILLETES} billetes por "
                    "cada denominación que exige registrar series.",
                )
            # La prevalidación informa qué billetes exigen serie; el envío las trae.
            if not self.prevalidacion:
                validar_series_del_desglose(
                    self.datos.desglose, self.denominaciones_con_serie, self._piezas()
                )
            # Antes de activar: un rechazo no debe dejar la cuenta Activa.
            quien = (
                self.datos.depositante
                if isinstance(self.datos, DepositoVentanilla)
                else None
            )
            if (
                quien is not None
                and quien.rol == "Autorizado"
                and quien.id_cliente is not None
                and not _puede_depositar_como_autorizado(
                    conn, peticion.cuenta, peticion.id_titular, quien.id_cliente
                )
            ):
                raise problema(
                    422,
                    "PERSONA_NO_AUTORIZADA",
                    "Quien deposita no es un autorizado vigente de la cuenta.",
                )
            self.persona = persona_ventanilla.depositante(
                conn,
                self.datos,
                peticion.id_titular,
                self.fecha_hora.date(),
                self.agencia,
            )
            return
        retiro = self.datos if isinstance(self.datos, RetiroVentanilla) else None
        presentante = retiro.id_cliente_presentante if retiro else None
        if presentante is None or not _puede_retirar(
            conn, peticion.cuenta, peticion.id_titular, presentante
        ):
            raise problema(
                422,
                "PERSONA_NO_AUTORIZADA",
                "Quien retira debe ser titular o autorizado vigente.",
            )
        self.persona = self.identificar_presentante(
            conn, peticion.id_titular, presentante
        )

    def identificar_presentante(
        self, conn: Connection, id_titular: int | None, presentante: int
    ) -> persona_ventanilla.PersonaVentanilla:
        retiro = self.datos if isinstance(self.datos, RetiroVentanilla) else None
        return persona_ventanilla.presentante_retiro(
            conn,
            id_titular,
            presentante,
            retiro.tipo_documento_verificado if retiro else None,
            retiro.numero_documento_verificado if retiro else None,
        )

    def presentante(self) -> int | None:
        retiro = self.datos if isinstance(self.datos, RetiroVentanilla) else None
        return retiro.id_cliente_presentante if retiro else None

    def verificar_custodio(
        self, conn: Connection, peticion: nucleo.Peticion, monto: Decimal, ingreso: bool
    ) -> None:
        if not ingreso and saldo_esperado(_totales(conn, self.id_jornada)) < monto:
            raise problema(
                409,
                "EFECTIVO_INSUFICIENTE_EN_CAJA",
                "La caja no tiene efectivo para el retiro.",
            )

    def solicitar_aprobacion(
        self, conn: Connection, peticion: nucleo.Peticion, tipo: str
    ) -> NoReturn:
        if self.fecha_hora is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        aprobacion_monetaria.solicitar(
            conn,
            self.usuario,
            self.id_jornada,
            self.datos,
            self.tipo,
            self.cajero,
            self.agencia,
            self.fecha_hora.date(),
            self.ip,
        )

    def catalogar(self, conn: Connection) -> None:
        if isinstance(self.deps, DependenciasVentanilla):
            self.deps = self.deps.con_catalogo(conn)

    def numerar(
        self, conn: Connection, peticion: nucleo.Peticion, tipo: str
    ) -> Numeracion:
        if peticion.fecha_hora is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        if isinstance(self.deps, DependenciasVentanilla):
            return self.deps.numerar_ventanilla(conn, peticion.fecha_hora, self.agencia)
        return self.deps.numerar(conn, tipo, "Normal")

    def campos_transaccion(self, peticion: nucleo.Peticion) -> dict[str, Any]:
        return {
            "id_jornada": self.id_jornada,
            "codigo_pais": self.deps.codigo_pais_origen,
            "ip": peticion.ip,
        }

    def despues_de_registrar(
        self, conn: Connection, peticion: nucleo.Peticion, id_transaccion: int
    ) -> None:
        if self.persona is not None:
            persona_ventanilla.registrar(conn, id_transaccion, self.persona)
        if self.tipo_propio is not None:
            tipos_propios.registrar(conn, id_transaccion, self.tipo_propio)

    def registrar_efectivo(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        tipo: str,
        ingreso: bool,
        id_transaccion: int,
        id_asiento: int,
    ) -> None:
        if self.jornada is None or peticion.id_fecha_contable is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        naturaleza = "I" if ingreso else "E"
        id_tipo = trx_repo.id_tipo_movimiento_caja(
            conn, self.deps.codigo_tipo_movimiento_caja(tipo, naturaleza), naturaleza
        )
        if id_tipo is None:
            raise problema(
                503,
                "CONFIGURACION_INCOMPLETA",
                "Falta configurar el tipo de movimiento de caja.",
            )
        trx_repo.insertar_movimiento_caja(
            conn,
            id_transaccion,
            self.id_jornada,
            self.jornada["IdAgencia"],
            id_tipo,
            self.datos.monto,
            self.datos.observacion,
            id_asiento,
            peticion.id_fecha_contable,
            desglose_json(self.datos.desglose) if self.datos.desglose else None,
        )
        # CAJ-10: las series, después del desglose de caja y antes del comprobante,
        # en la misma transacción. Un rechazo del procedimiento lo revierte todo.
        if ingreso:
            for pieza in self._piezas():
                registrar_series(
                    conn,
                    self.usuario,
                    self.cajero,
                    id_transaccion,
                    pieza,
                    self.ip,
                    transaccion_compartida=True,
                )

    def resultado(
        self, conn: Connection, peticion: nucleo.Peticion, fila: Fila, descripcion: str
    ) -> Comprobante:
        comprobante = self._con_tipo_propio(
            _comprobante(
                conn, fila, None if self.ingreso else self.datos.desglose, descripcion
            )
        )
        if self.denominaciones_con_serie:
            # Explícito para el frontend: qué quedó registrado en el acto y qué falta.
            registradas = {p.id_denominacion: len(p.series) for p in self._piezas()}
            comprobante = comprobante.model_copy(
                update={
                    "denominaciones_con_serie": self.denominaciones_con_serie,
                    "series_registradas": [
                        SeriesRegistradas(id_denominacion=d, cantidad=n)
                        for d, n in sorted(registradas.items())
                    ],
                    "series_pendientes": [
                        d for d in self.denominaciones_con_serie if d not in registradas
                    ],
                }
            )
        if self.ingreso and self.jornada is not None:
            excedente = _excedente_efectivo(conn, self.jornada, self.id_jornada)
            if excedente is not None:
                # Se acepta el depósito; la devolución a bóveda es CAJ-07.
                comprobante = comprobante.model_copy(
                    update={"excedente_limite_efectivo": excedente}
                )
        return comprobante

    def guardar_rechazo_sin_cuenta(
        self,
        conn: Connection,
        peticion: nucleo.Peticion,
        tipo: str,
        rechazo: nucleo.Rechazo,
    ) -> int:
        if peticion.fecha_hora is None:
            raise RuntimeError("Estado interno incompleto de la operación.")
        return reintentos.guardar_sin_cuenta(
            conn,
            self.datos,
            self.huella,
            self._agencia_actual(),
            self.id_jornada,
            self.cajero,
            self.tipo,
            peticion.fecha_hora,
            rechazo.error,
        )


def _contexto_ventanilla(
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: OperacionVentanilla,
    ip: str,
    deps: DependenciasOperacion,
    tipo: TipoVentanilla,
    id_solicitud_aprobada: int | None,
    clase: "type[AdaptadorVentanilla] | None" = None,
) -> tuple[int, nucleo.ContextoOperacion[Comprobante]]:
    cajero = exigir_id_interno(id_interno)
    huella = reintentos.huella_peticion(datos)
    adaptador = (clase or AdaptadorVentanilla)(
        deps, usuario, cajero, id_jornada, datos, tipo, huella, ip
    )
    peticion = nucleo.Peticion(
        usuario=usuario,
        id_usuario=cajero,
        ip=ip,
        clave=datos.registro_unico,
        huella=huella,
        id_solicitud_aprobada=id_solicitud_aprobada,
    )
    return canal_inicial(deps), nucleo.ContextoOperacion(adaptador, peticion)


def canal_inicial(deps: DependenciasOperacion) -> int:
    """Canal con el que se invoca al núcleo.

    Ventanilla lo resuelve el núcleo desde el catálogo, después de las banderas (0 aquí).
    Unas dependencias sin configurar responden 501 auditado en el núcleo.
    """
    if isinstance(deps, DependenciasVentanilla):
        return 0
    try:
        return deps.id_canal_ventanilla
    except HTTPException as error:
        if error.status_code != 501:
            raise
        return 0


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
    transaccion_compartida: bool = False,
    clase: "type[AdaptadorVentanilla] | None" = None,
) -> tuple[Comprobante, bool]:
    """Operación de efectivo sobre el núcleo E7-01. Devuelve (comprobante, es_repeticion).

    `clase` permite a un producto de ventanilla (aporte E7-10) añadir sus reglas sin
    duplicar jornada, desglose, persona presente, efectivo ni comprobante.
    """
    canal, contexto = _contexto_ventanilla(
        usuario,
        id_interno,
        id_jornada,
        datos,
        ip,
        deps,
        tipo,
        id_solicitud_aprobada,
        clase,
    )
    return nucleo.ejecutar_operacion(
        conn,
        tipo,
        canal,
        datos.id_cuenta,
        datos.monto,
        contexto,
        transaccion_compartida=transaccion_compartida,
    )


def prevalidar_ventanilla(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_jornada: int,
    datos: OperacionVentanilla,
    deps: DependenciasOperacion,
    tipo: TipoVentanilla,
    clase: "type[AdaptadorVentanilla] | None" = None,
) -> nucleo.Prevalidacion:
    """E7-03/E7-10: las validaciones del depósito, retiro o aporte sin registrar nada."""
    canal, contexto = _contexto_ventanilla(
        usuario, id_interno, id_jornada, datos, "", deps, tipo, None, clase
    )
    return nucleo.prevalidar(conn, tipo, canal, datos.id_cuenta, datos.monto, contexto)


# --- CAJ-10: series de billetes ----------


def validar_series_del_desglose(
    desglose: list[Desglose] | None,
    denominaciones_con_serie: list[int] | None,
    piezas: list[SeriesBilletesRequest],
) -> None:
    """Series entregadas en el mismo acto del depósito (cobro de crédito, E9-09).

    Una serie distinta por cada billete del desglose cuya denominación exige serie
    según `CAJ_SERIES_DENOMINACIONES` (la lista que calcula `AdaptadorVentanilla`), y
    ninguna pieza de otra denominación. `usp_RegistrarSeriesBilletes` vuelve a
    comprobar cada pieza al registrarla.
    """
    exigidas = set(denominaciones_con_serie or ())
    esperadas = {
        pieza.id_denominacion: pieza.cantidad
        for pieza in desglose or ()
        if pieza.id_denominacion in exigidas
    }
    declaradas = {pieza.id_denominacion: pieza.cantidad_declarada for pieza in piezas}
    series = [normalizar_serie(serie) for pieza in piezas for serie in pieza.series]
    if (
        declaradas != esperadas
        or len(piezas) != len(esperadas)
        or len(series) != len(set(series))
    ):
        raise problema(
            409,
            "SERIES_EFECTIVO_NO_COINCIDEN",
            "Indique una serie distinta por cada billete que la requiera en el desglose.",
        )


def registrar_series(
    conn: Connection,
    usuario: Usuario,
    id_interno: int | None,
    id_transaccion: int,
    datos: SeriesBilletesRequest,
    ip: str,
    *,
    transaccion_compartida: bool = False,
) -> None:
    """Registra las series de billetes de un depósito completado."""

    if transaccion_compartida and not conn.in_transaction():
        raise RuntimeError("El registro de series requiere una transacción abierta.")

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

        with nullcontext() if transaccion_compartida else conn.begin():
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
                transaccion["TipoTransaccion"] not in INGRESOS_VENTANILLA
                or transaccion["TipoOperacion"] != "Normal"
                or transaccion["Estado"] != "Completada"
            ):
                raise problema(
                    409,
                    "TRANSACCION_NO_ES_DEPOSITO",
                    "La transacción no es un ingreso de efectivo completado de "
                    "ventanilla.",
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
                json.dumps([normalizar_serie(serie) for serie in datos.series]),
            )
            registro.confirmar(conn)
