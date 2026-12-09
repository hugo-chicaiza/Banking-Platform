"""Recalculo idempotente de días vencidos con condiciones aprobadas (E9-11)."""

from datetime import date

from sqlalchemy import Connection, text

from app.core.database.db import get_engine
from app.core.tareas.ejecutor import Conteo
from app.core.trazabilidad import trace_id
from app.modules.contabilidad.service import obtener_fecha_contable_actual
from app.modules.creditos import configuracion
from app.modules.creditos.configuracion_schemas import Condiciones

CODIGO = "CRE_CUOTAS_VENCIDAS"
LOTE = 200
_CREDITOS = text("""
    SELECT TOP (:lote) c.IdCredito,c.IdSubProducto,c.DiasMora,c.Estado,
           c.EstadoCartera,MIN(q.Vencimiento) AS VencimientoPendiente
    FROM Credito.Credito c WITH (UPDLOCK,ROWLOCK)
    LEFT JOIN Credito.CreditoCuota q WITH (UPDLOCK,HOLDLOCK)
      ON q.IdCredito=c.IdCredito AND q.Estado NOT IN ('PAGADA','CANCELADA')
      AND q.ReemplazadaDesde IS NULL
    WHERE c.Estado IN ('Vigente','Vencido') AND c.IdCredito>:cursor
    GROUP BY c.IdCredito,c.IdSubProducto,c.DiasMora,c.Estado,c.EstadoCartera
    ORDER BY c.IdCredito
""")
_CUOTAS = text("""
    SET NOCOUNT ON;
    DECLARE @cambios TABLE(IdCuota bigint, EstadoNuevo varchar(20), EstadoAnterior varchar(20));
    UPDATE Credito.CreditoCuota
    SET Estado=CASE
        WHEN Vencimiento<DATEADD(day,-:gracia,:fecha) THEN 'VENCIDA'
        WHEN Estado='VENCIDA' THEN
            CASE WHEN CapitalAbonado>0 OR InteresPagado>0
                       OR SegurosPagados>0 OR ImpuestosPagados>0
                 THEN 'PARCIAL' ELSE 'PENDIENTE' END
        ELSE Estado END
    OUTPUT inserted.IdCuota,inserted.Estado,deleted.Estado INTO @cambios
    WHERE IdCredito=:credito
      AND ReemplazadaDesde IS NULL
      AND Estado IN ('PENDIENTE','PARCIAL','VENCIDA')
      AND ((Vencimiento<DATEADD(day,-:gracia,:fecha) AND Estado<>'VENCIDA')
           OR (Vencimiento>=DATEADD(day,-:gracia,:fecha) AND Estado='VENCIDA'));
    SELECT IdCuota,EstadoNuevo,EstadoAnterior FROM @cambios;
    SET NOCOUNT OFF;
""")
_CREDITO = text("""
    UPDATE Credito.Credito
    SET DiasMora=:dias,
        Estado=CASE WHEN :dias>0 THEN 'Vencido'
                    WHEN Estado='Vencido' THEN 'Vigente' ELSE Estado END,
        EstadoCartera=CASE WHEN EstadoCartera='NoDevenga' THEN 'NoDevenga'
                           WHEN :dias>0 THEN 'Vencida'
                           WHEN EstadoCartera='Vencida' THEN 'PorVencer'
                           ELSE EstadoCartera END
    WHERE IdCredito=:credito
      AND (DiasMora<>:dias OR (:dias>0 AND Estado<>'Vencido')
           OR (:dias=0 AND Estado='Vencido')
           OR (:dias>0 AND EstadoCartera NOT IN ('Vencida','NoDevenga'))
           OR (:dias=0 AND EstadoCartera='Vencida'))
""")
_EVENTO = text("""
    INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
    VALUES(:credito,'MoraActualizada',:detalle,NULL)
""")
_EVENTO_CUOTA = text("""
    INSERT Credito.CreditoEvento(IdCredito,TipoEvento,Detalle,UsuarioID)
    VALUES(:credito,'CRE_CUOTA_VENCIDA',:detalle,NULL)
""")


def dias_mora(fecha: date, vencimiento: date | None, dias_gracia: int) -> int:
    """Días posteriores al vencimiento y a la gracia aprobada; el vencimiento no cuenta."""
    if dias_gracia < 0:
        raise ValueError("Los días de gracia no pueden ser negativos.")
    if vencimiento is None:
        return 0
    return min(32767, max(0, (fecha - vencimiento).days - dias_gracia))


def _gracia_confirmada(
    conn: Connection, id_subproducto: int, fecha: date
) -> int | None:
    filas = configuracion.vigente(
        conn, "condiciones", id_subproducto, fecha, solo_confirmadas=True
    )
    if not filas or len(filas) != 1:
        return None
    return Condiciones.model_validate(filas[0]).dias_gracia_mora


def _actualizar(conn: Connection, fila, fecha: date, trace: str) -> tuple[int, int]:
    gracia = _gracia_confirmada(conn, int(fila.IdSubProducto), fecha)
    if gracia is None:
        return 0, 1
    dias = dias_mora(fecha, fila.VencimientoPendiente, gracia)
    cuotas = (
        conn.execute(
            _CUOTAS,
            {
                "credito": fila.IdCredito,
                "fecha": fecha,
                "gracia": gracia,
            },
        )
        .mappings()
        .all()
    )
    for cuota in cuotas:
        if (
            cuota["EstadoNuevo"] == "VENCIDA"
            and cuota["EstadoNuevo"] != cuota["EstadoAnterior"]
        ):
            conn.execute(
                _EVENTO_CUOTA,
                {
                    "credito": fila.IdCredito,
                    "detalle": (
                        f"Cuota:{cuota['IdCuota']};fecha:{fecha.isoformat()};"
                        f"DiasGracia:{gracia};TraceId:{trace}"
                    ),
                },
            )
    actualizados = conn.execute(
        _CREDITO,
        {"credito": fila.IdCredito, "dias": dias},
    ).rowcount
    if actualizados or cuotas:
        detalle = (
            f"DiasMora:{fila.DiasMora}->{dias};fecha:{fecha.isoformat()};"
            f"CuotasActualizadas:{len(cuotas)};TraceId:{trace}"
        )
        conn.execute(_EVENTO, {"credito": fila.IdCredito, "detalle": detalle})
    return max(0, actualizados) + len(cuotas), 0


def ejecutar() -> Conteo:
    """Procesa lotes con configuración confirmada; cargos y asientos son otro flujo."""
    motor = get_engine("cooperativa")
    with motor.connect() as conn:
        fecha = obtener_fecha_contable_actual(conn)["fecha"]

    trace = trace_id()
    cursor = 0
    conteo = Conteo()
    while True:
        with motor.begin() as conn:
            filas = conn.execute(
                _CREDITOS,
                {"lote": LOTE, "cursor": cursor},
            ).all()
            if not filas:
                return conteo
            for fila in filas:
                conteo.procesados += 1
                cursor = int(fila.IdCredito)
                modificados, errores = _actualizar(conn, fila, fecha, trace)
                conteo.modificados += modificados
                conteo.errores += errores
        if len(filas) < LOTE:
            return conteo
