"""E7-12 · Lista de fin de día de una agencia (solo lectura).

No cierra nada: informa qué falta antes del cierre diario contable (E4-06). Igual que
en ese cierre, una verificación NO_DISPONIBLE no impide que la agencia esté lista.

Las bóvedas se comparan con su saldo actual, porque no se guarda un saldo por día.
"""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.security.auth import Usuario
from app.core.security.operador import exigir_agencia_autorizada
from app.modules.caja import interbancarias_fin_dia
from app.modules.caja.schemas import FinDeDia, PendienteFinDeDia, PuntoFinDeDia
from app.modules.contabilidad import cierre_diario_repository as cierre
from app.modules.contabilidad import repository as contabilidad
from app.modules.contabilidad.service import ahora_ecuador, resolver_id_fecha_contable
from app.modules.interbancarias import auxiliar, seguimiento

Fila = dict[str, Any]
Estado = Literal["OK", "FALLIDO", "NO_DISPONIBLE"]

_MAXIMO_PENDIENTES = 50
_DESFASE_UTC = timedelta(hours=5)  # SolicitudAprobacion guarda UTC; Ecuador es UTC-5
# Una apertura en fin de semana o feriado pasa a un día contable posterior
_MARGEN_APERTURA = timedelta(days=15)


def _filas(conn: Connection, sql: str, parametros: dict[str, Any]) -> list[Fila]:
    return [dict(fila) for fila in conn.execute(text(sql), parametros).mappings()]


# ---------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------


def jornadas(conn: Connection, agencia: str, fecha: date) -> list[Fila]:
    """Jornadas cerradas del día y abiertas del día o anteriores, con su cuadre.

    Una jornada abierta cuya apertura no cubre el calendario cuenta por su fecha.
    """
    return _filas(
        conn,
        """
        SELECT j.IdJornadaCaja, j.Estado, c.SaldoFinalFisico, c.DiferenciaDinero,
               c.IdAutorizadoPor,
               COALESCE((
                   SELECT SUM(d.Monto) FROM Caja.DevolucionesCaja AS d
                   WHERE d.IdJornadaCaja = j.IdJornadaCaja AND d.Estado = 'REGISTRADA'
                     AND d.IdCuadreCaja IS NOT NULL
               ), 0) AS Devuelto,
               (SELECT COUNT(*) FROM Caja.SolicitudDevolucion AS s
                WHERE s.IdJornadaCaja = j.IdJornadaCaja AND s.Resultado IS NULL
                  AND s.Cancelada = 0) AS DevolucionesPendientes
        FROM Caja.JornadasCaja AS j
        LEFT JOIN Contabilidad.FechaContable AS f
          ON f.IdFechaContable = Contabilidad.fn_IdFechaContable(j.FechaHoraApertura)
        OUTER APPLY (
            SELECT TOP (1) q.SaldoFinalFisico, q.DiferenciaDinero, q.IdAutorizadoPor
            FROM Caja.CuadreCaja AS q WHERE q.IdJornadaCaja = j.IdJornadaCaja
            ORDER BY q.IdCuadreCaja
        ) AS c
        WHERE j.IdAgencia = :agencia
          AND ((j.Estado = 'ABIERTA'
                AND COALESCE(f.Fecha, CAST(j.FechaHoraApertura AS date)) <= :fecha)
               OR (j.Estado = 'CERRADA' AND f.Fecha = :fecha
                   AND j.FechaHoraApertura >= :desde AND j.FechaHoraApertura < :hasta))
        ORDER BY j.IdJornadaCaja
        """,
        {
            "agencia": agencia,
            "fecha": fecha,
            "desde": fecha - _MARGEN_APERTURA,
            "hasta": fecha + timedelta(days=1),
        },
    )


def bovedas_descuadradas(conn: Connection, agencia: str) -> list[Fila]:
    return _filas(
        conn,
        """
        SELECT b.IdBoveda AS Id
        FROM Boveda.Boveda AS b
        LEFT JOIN Boveda.BovedaDenominacion AS bd ON bd.IdBoveda = b.IdBoveda
        LEFT JOIN Catalogo.Denominacion AS d ON d.IdDenominacion = bd.IdDenominacion
        WHERE b.IdAgencia = :agencia
        GROUP BY b.IdBoveda, b.SaldoActual
        HAVING b.SaldoActual <> COALESCE(SUM(bd.CantidadActual * d.Valor), 0)
        ORDER BY b.IdBoveda
        """,
        {"agencia": agencia},
    )


def solicitudes_efectivo(conn: Connection, agencia: str, fecha: date) -> list[Fila]:
    """Dotaciones y movimientos de bóveda que nadie ha resuelto."""
    return _filas(
        conn,
        """
        SELECT 'SOLICITUD_DOTACION' AS Tipo, s.IdSolicitud AS Id, s.IdJornada
        FROM Caja.SolicitudDotacion AS s
        JOIN Contabilidad.FechaContable AS f ON f.IdFechaContable = s.IdFechaContable
        WHERE s.IdAgencia = :agencia AND s.Estado = 'PENDIENTE' AND f.Fecha <= :fecha
        UNION ALL
        SELECT 'SOLICITUD_BOVEDA', m.IdSolicitudMovimiento, NULL
        FROM Boveda.SolicitudMovimientoBoveda AS m
        WHERE m.IdAgencia = :agencia AND m.Estado = 'PENDIENTE'
          AND m.FechaSolicitud < :hasta
        ORDER BY Tipo, Id
        """,
        {
            "agencia": agencia,
            "fecha": fecha,
            "hasta": datetime.combine(fecha + timedelta(days=1), time.min),
        },
    )


def aprobaciones(organizacion: str, agencia: str, fecha: date) -> list[Fila]:
    """Solicitudes E0-08 en curso de la agencia (SeguridadDB)."""
    from app.modules.aprobaciones.router import servicio

    with servicio().seguridad.connect() as seg:
        return _filas(
            seg,
            """
            SELECT 'SOLICITUD_APROBACION' AS Tipo, IdSolicitud AS Id
            FROM Seguridad.SolicitudAprobacion
            WHERE IdOrganizacion = :org AND IdAgencia = CAST(:agencia AS char(3))
              AND EnCurso = 1 AND FechaSolicitud < :hasta
            ORDER BY IdSolicitud
            """,
            {
                "org": organizacion,
                "agencia": agencia,
                "hasta": datetime.combine(fecha + timedelta(days=1), time.min)
                + _DESFASE_UTC,
            },
        )


# ---------------------------------------------------------------------
# Puntos
# ---------------------------------------------------------------------


# (tipo, id, id que va en el enlace)
Pendiente = tuple[str, int, int]

_RUTAS: dict[str, Callable[[int], str]] = {
    "JORNADA": lambda i: f"/api/v1/caja/jornadas/{i}",
    # La dotación no tiene consulta propia: se lista en su jornada
    "SOLICITUD_DOTACION": lambda i: f"/api/v1/caja/jornadas/{i}/solicitudes-dotacion",
    "BOVEDA": lambda i: f"/api/v1/boveda/bovedas/{i}",
    "SOLICITUD_BOVEDA": lambda i: f"/api/v1/boveda/solicitudes-movimiento/{i}",
    "SOLICITUD_APROBACION": lambda i: f"/api/v1/aprobaciones/{i}",
}


def _punto(
    codigo: str, nombre: str, pendientes: list[Pendiente], ok: str, fallo: str
) -> PuntoFinDeDia:
    total = len(pendientes)
    return PuntoFinDeDia(
        codigo=codigo,
        nombre=nombre,
        estado="FALLIDO" if total else "OK",
        cantidad=total,
        detalle=f"{total} {fallo}" if total else ok,
        pendientes=[
            PendienteFinDeDia(tipo=tipo, id=id_, enlace=_RUTAS[tipo](destino))
            for tipo, id_, destino in pendientes[:_MAXIMO_PENDIENTES]
        ],
    )


def _no_disponible(codigo: str, nombre: str, detalle: str) -> PuntoFinDeDia:
    return PuntoFinDeDia(
        codigo=codigo,
        nombre=nombre,
        estado="NO_DISPONIBLE",
        cantidad=None,
        detalle=detalle,
        pendientes=[],
    )


def _conteo_pendiente(jornada: Fila) -> bool:
    if jornada["SaldoFinalFisico"] is None:
        return True
    return (
        Decimal(jornada["DiferenciaDinero"]) != 0 and jornada["IdAutorizadoPor"] is None
    )


def _efectivo_pendiente(jornada: Fila) -> bool:
    return (
        jornada["SaldoFinalFisico"] is None
        or Decimal(jornada["SaldoFinalFisico"]) - Decimal(jornada["Devuelto"]) != 0
        or jornada["DevolucionesPendientes"] > 0
    )


def _puntos_jornadas(filas: list[Fila]) -> list[PuntoFinDeDia]:
    def de(cumple: Callable[[Fila], bool]) -> list[Pendiente]:
        ids = [f["IdJornadaCaja"] for f in filas if cumple(f)]
        return [("JORNADA", i, i) for i in ids]

    return [
        _punto(
            "JORNADAS_CERRADAS",
            "Jornadas cerradas",
            de(lambda f: f["Estado"] == "ABIERTA"),
            "No hay jornadas abiertas del día ni de días anteriores.",
            "jornada(s) abierta(s) del día o de días anteriores.",
        ),
        _punto(
            "CONTEOS_AUTORIZADOS",
            "Conteos autorizados",
            de(_conteo_pendiente),
            "Todos los conteos están registrados y sus diferencias, autorizadas.",
            "jornada(s) sin conteo o con una diferencia sin autorizar.",
        ),
        _punto(
            "EFECTIVO_DEVUELTO",
            "Efectivo devuelto",
            de(_efectivo_pendiente),
            "Todo el efectivo contado volvió a bóveda.",
            "jornada(s) con efectivo sin devolver a bóveda.",
        ),
    ]


def _punto_solicitudes(
    conn: Connection, usuario: Usuario, agencia: str, fecha: date
) -> PuntoFinDeDia:
    codigo, nombre = "SOLICITUDES_RESUELTAS", "Solicitudes resueltas"
    if usuario.id_organizacion is None:
        return _no_disponible(
            codigo, nombre, "La sesión no tiene organización para consultarlas."
        )
    filas = solicitudes_efectivo(conn, agencia, fecha)
    filas += aprobaciones(usuario.id_organizacion, agencia, fecha)
    return _punto(
        codigo,
        nombre,
        [(f["Tipo"], f["Id"], f.get("IdJornada") or f["Id"]) for f in filas],
        "No hay solicitudes pendientes del día ni de días anteriores.",
        "solicitud(es) pendiente(s) del día o de días anteriores.",
    )


def _dia(conn: Connection, fecha: date | None) -> Fila:
    id_vigente = resolver_id_fecha_contable(conn, ahora_ecuador())
    vigente = contabilidad.obtener_por_id(conn, id_vigente)
    if vigente is None:
        raise problema(
            500,
            "CALENDARIO_SIN_FECHA",
            "El calendario contable no tiene fechas cargadas para este período",
        )
    pedida = fecha or vigente["fecha"]
    if pedida > vigente["fecha"]:
        raise problema(
            400, "FECHA_FUTURA", "La fecha es posterior al día contable vigente."
        )
    dia = cierre.dia_por_fecha(conn, pedida)
    if dia is None:
        raise problema(
            404, "FECHA_NO_ENCONTRADA", "La fecha no está en el calendario contable."
        )
    return dia


def _punto_interbancarias(
    conn: Connection, usuario: Usuario, agencia: str, dia: Fila
) -> PuntoFinDeDia:
    codigo = "INTERBANCARIAS_ENVIADAS"
    nombre = "Órdenes interbancarias procesadas"
    org = usuario.id_organizacion
    if org and auxiliar.instalada(conn):
        pendientes = seguimiento.pendientes_envio(conn, org, agencia, dia)
        if pendientes is not None:
            return PuntoFinDeDia(
                codigo=codigo,
                nombre=nombre,
                estado="FALLIDO" if pendientes else "OK",
                cantidad=pendientes,
                detalle=f"{pendientes} orden(es) aprobadas pendientes de envío al corte.",
                pendientes=[],
            )
    return _no_disponible(
        codigo, nombre, "El corte interbancario todavía no está disponible."
    )


def consultar(
    conn: Connection, usuario: Usuario, agencia: str, fecha: date | None
) -> FinDeDia:
    exigir_agencia_autorizada(usuario, agencia)
    dia = _dia(conn, fecha)
    puntos = [
        *_puntos_jornadas(jornadas(conn, agencia, dia["fecha"])),
        _punto(
            "BOVEDA_CUADRADA",
            "Saldo de bóveda igual a sus denominaciones",
            [("BOVEDA", f["Id"], f["Id"]) for f in bovedas_descuadradas(conn, agencia)],
            "El saldo actual de cada bóveda coincide con sus denominaciones.",
            "bóveda(s) con saldo distinto de sus denominaciones.",
        ),
        _punto_solicitudes(conn, usuario, agencia, dia["fecha"]),
        _punto_interbancarias(conn, usuario, agencia, dia),
    ]
    if usuario.id_organizacion:
        puntos.extend(
            interbancarias_fin_dia.consultar(
                conn,
                usuario.id_organizacion,
                agencia,
                dia["id_fecha_contable"],
                dia["fecha"],
                dia["estado_cierre"] == "CERRADO",
            )
        )
    return FinDeDia(
        id_agencia=agencia,
        fecha=dia["fecha"],
        id_fecha_contable=dia["id_fecha_contable"],
        dia_cerrado=dia["estado_cierre"] == "CERRADO",
        listo=all(p.estado != "FALLIDO" for p in puntos),
        puntos=puntos,
    )
