"""Devengo diario de mora sobre capital vencido (E9-11)."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import trace_id
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.creditos import configuracion
from app.modules.creditos.configuracion_schemas import Condiciones, Recargo

CODIGO = "CRE_MORA"
CENTAVO = Decimal("0.01")
BASE_ANUAL = Decimal(360)
LOTE = 200

_CUOTAS = text("""
    SELECT TOP (:lote) q.IdCuota,q.IdCredito,q.Numero,q.Vencimiento,
           q.CapitalOriginal,c.IdSubProducto,c.TasaNominalAnual,s.IdTipoCredito
    FROM Credito.CreditoCuota q WITH (UPDLOCK,ROWLOCK)
    JOIN Credito.Credito c WITH (HOLDLOCK) ON c.IdCredito=q.IdCredito
    JOIN Credito.CreditoSolicitud s ON s.IdSolicitud=c.IdSolicitud
    WHERE q.IdCuota>:cursor AND q.Estado<>'CANCELADA'
      AND (q.VigenteDesde IS NULL OR q.VigenteDesde<=:fecha)
      AND (q.ReemplazadaDesde IS NULL OR q.ReemplazadaDesde>:fecha)
      AND q.Vencimiento<:fecha AND c.Estado<>'Anulado'
    ORDER BY q.IdCuota
""")
_PAGOS = text("""
    SELECT p.Capital,p.FechaPago,r.FechaReverso
    FROM Credito.CreditoCuotaPago p WITH (HOLDLOCK)
    LEFT JOIN Credito.CreditoCuotaPagoReverso r WITH (HOLDLOCK)
      ON r.IdCreditoCuotaPago=p.IdCreditoCuotaPago
    WHERE p.IdCuota=:cuota
    ORDER BY p.FechaPago,p.IdCreditoCuotaPago
""")
_FECHAS = text("""
    SELECT FechaCalculo FROM Credito.CreditoCuotaMora WITH (UPDLOCK,HOLDLOCK)
    WHERE IdCuota=:cuota
""")
_INSERTAR = text("""
    INSERT Credito.CreditoCuotaMora(
        IdCuota,CapitalVencido,TasaMoraAnual,DiasMora,RecargoMora,FechaCalculo,
        Liquidada,FechaLiquidacion,FechaInicioMora,FechaFinMora
    )
    SELECT :cuota,:capital,:tasa,1,:mora,:fecha,0,NULL,:inicio,:fecha
    WHERE NOT EXISTS (
        SELECT 1 FROM Credito.CreditoCuotaMora WITH (UPDLOCK,HOLDLOCK)
        WHERE IdCuota=:cuota AND FechaCalculo=:fecha
    )
""")


@dataclass(frozen=True)
class PagoCapital:
    capital: Decimal
    fecha_pago: date
    fecha_reverso: date | None


def tasa_mora_anual(tasa_nominal: Decimal, recargo_porcentaje: Decimal) -> Decimal:
    """Recargo regulado como proporción de la tasa nominal vigente al iniciar mora."""
    if (
        not tasa_nominal.is_finite()
        or not Decimal(0) <= tasa_nominal <= Decimal(1)
        or not recargo_porcentaje.is_finite()
        or not Decimal(0) <= recargo_porcentaje <= Decimal(10)
    ):
        raise ValueError("Tasa o recargo de mora fuera de límites.")
    return (tasa_nominal * (Decimal(1) + recargo_porcentaje / Decimal(100))).quantize(
        Decimal("0.0000001"), rounding=ROUND_HALF_UP
    )


def recargo_diario(capital_vencido: Decimal, tasa_anual: Decimal) -> Decimal:
    if (
        not capital_vencido.is_finite()
        or capital_vencido <= 0
        or capital_vencido != capital_vencido.quantize(CENTAVO)
        or not tasa_anual.is_finite()
        or tasa_anual < 0
    ):
        raise ValueError("Capital vencido o tasa de mora inválidos.")
    return (capital_vencido * tasa_anual / BASE_ANUAL).quantize(
        CENTAVO, rounding=ROUND_HALF_UP
    )


def capital_vencido_en_fecha(
    capital_original: Decimal, pagos: tuple[PagoCapital, ...], fecha: date
) -> Decimal:
    capital = capital_original
    for pago in pagos:
        if pago.fecha_pago <= fecha:
            capital -= pago.capital
        if pago.fecha_reverso is not None and pago.fecha_reverso <= fecha:
            capital += pago.capital
    if capital < 0 or capital > capital_original:
        raise ValueError("El historial de capital de la cuota no cuadra.")
    return capital.quantize(CENTAVO)


def fechas_mora_pendientes(
    vencimiento: date,
    dias_gracia: int,
    fecha_hasta: date,
    calculadas: frozenset[date],
) -> tuple[date, ...]:
    if dias_gracia < 0:
        raise ValueError("Los días de gracia no pueden ser negativos.")
    fecha = vencimiento + timedelta(days=dias_gracia + 1)
    pendientes: list[date] = []
    while fecha <= fecha_hasta:
        if fecha not in calculadas:
            pendientes.append(fecha)
        fecha += timedelta(days=1)
    return tuple(pendientes)


def _condiciones(conn: Connection, subproducto: int, fecha: date) -> Condiciones | None:
    filas = configuracion.vigente(
        conn, "condiciones", subproducto, fecha, solo_confirmadas=True
    )
    if not filas or len(filas) != 1:
        return None
    return Condiciones.model_validate(filas[0])


def _recargo(
    conn: Connection,
    id_tipo: int,
    fecha: date,
    dias_desde_vencimiento: int,
    cache: dict[tuple[int, date], tuple[Recargo, ...] | None],
) -> Recargo | None:
    clave = id_tipo, fecha
    if clave not in cache:
        filas = configuracion.vigente(
            conn, "recargos", id_tipo, fecha, solo_confirmadas=True
        )
        cache[clave] = (
            tuple(Recargo.model_validate(fila) for fila in filas) if filas else None
        )
    filas_recargo = cache[clave]
    if not filas_recargo:
        return None
    candidatas = [
        fila
        for fila in filas_recargo
        if fila.dias_desde <= dias_desde_vencimiento
        and (fila.dias_hasta is None or dias_desde_vencimiento <= fila.dias_hasta)
    ]
    if len(candidatas) != 1:
        return None
    return candidatas[0]


def _procesar_cuota(
    conn: Connection,
    fila,
    fecha: date,
    trace: str,
    cache: dict[tuple[int, date], tuple[Recargo, ...] | None],
    gracias: dict[tuple[int, date], Condiciones | None],
) -> tuple[int, int]:
    pagos = tuple(
        PagoCapital(
            Decimal(str(p.Capital)),
            p.FechaPago,
            p.FechaReverso,
        )
        for p in conn.execute(_PAGOS, {"cuota": fila.IdCuota}).mappings()
    )
    calculadas = frozenset(
        f.FechaCalculo for f in conn.execute(_FECHAS, {"cuota": fila.IdCuota}).all()
    )
    insertadas = 0
    errores = 0
    capital_original = Decimal(str(fila.CapitalOriginal))
    for dia in fechas_mora_pendientes(
        fila.Vencimiento,
        0,
        fecha,
        calculadas,
    ):
        capital = capital_vencido_en_fecha(capital_original, pagos, dia)
        dias_desde_vencimiento = (dia - fila.Vencimiento).days
        if not capital:
            continue
        clave = int(fila.IdSubProducto), dia
        if clave not in gracias:
            gracias[clave] = _condiciones(conn, *clave)
        condiciones = gracias[clave]
        if condiciones is None:
            errores += 1
            continue
        if dias_desde_vencimiento <= condiciones.dias_gracia_mora:
            continue
        recargo = _recargo(
            conn,
            int(fila.IdTipoCredito),
            dia,
            dias_desde_vencimiento,
            cache,
        )
        if recargo is not None:
            tasa = tasa_mora_anual(
                Decimal(str(fila.TasaNominalAnual)), recargo.recargo_sobre_tasa
            )
            monto = recargo_diario(capital, tasa)
            inicio = dia - timedelta(days=1)
            guardado = conn.execute(
                _INSERTAR,
                {
                    "cuota": fila.IdCuota,
                    "capital": capital,
                    "tasa": tasa,
                    "mora": monto,
                    "fecha": dia,
                    "inicio": inicio,
                },
            ).rowcount
            insertadas += max(guardado, 0)
        else:
            errores += 1
    if insertadas:
        conn.execute(
            text("""
                INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
                VALUES(:credito,'MoraDevengada',:detalle,NULL)
            """),
            {
                "credito": fila.IdCredito,
                "detalle": (
                    f"Cuota:{fila.Numero};Periodos:{insertadas};Fecha:{fecha.isoformat()};"
                    f"TraceId:{trace}"
                ),
            },
        )
    return insertadas, errores


def ejecutar() -> Conteo:
    motor = get_engine("cooperativa")
    with motor.connect() as conn:
        fecha = obtener_fecha_contable_actual(conn)["fecha"]
    trace = trace_id()
    cache: dict[tuple[int, date], tuple[Recargo, ...] | None] = {}
    gracias: dict[tuple[int, date], Condiciones | None] = {}
    cursor = 0
    conteo = Conteo()
    while True:
        with motor.begin() as conn:
            filas = conn.execute(
                _CUOTAS,
                {"lote": LOTE, "cursor": cursor, "fecha": fecha},
            ).all()
            if not filas:
                return conteo
            for fila in filas:
                cursor = int(fila.IdCuota)
                conteo.procesados += 1
                nuevos, errores = _procesar_cuota(
                    conn, fila, fecha, trace, cache, gracias
                )
                conteo.modificados += nuevos
                conteo.errores += errores
        if len(filas) < LOTE:
            return conteo
