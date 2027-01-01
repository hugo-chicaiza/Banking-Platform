"""Persistencia de certificados. El servicio consumidor controla la transacción."""

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, column, func, select, text
from sqlalchemy.sql.expression import TableClause

from app.core.api.errors import problema
from app.core.database.entidad import declarar_recurso, id_actual
from app.modules.clientes import repository as clientes_repo
from app.modules.contabilidad import cuentas_producto
from app.modules.contabilidad.asientos import cuenta_imputable_ordinaria
from app.modules.organizacion import segmento
from app.modules.organizacion.repository import obtener_entidad


def cuenta(
    conn: Connection,
    id_cuenta: int,
    agencia: str | None,
    *,
    bloquear_titular: bool = False,
) -> dict[str, Any]:
    parametros = {"cuenta": id_cuenta, "agencia": agencia}
    titular = None
    if bloquear_titular:
        titular = conn.execute(
            text("""
                SELECT c.IdCliente FROM Cuentas.Cuenta c
                JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=c.IdSubProducto
                WHERE c.IdCuenta=:cuenta AND c.IdAgencia=:agencia
                  AND s.CodigoSubProducto='APO001-STD'
            """),
            parametros,
        ).scalar_one_or_none()
        if titular is not None:
            clientes_repo.bloquear_cliente(conn, titular)
    fila = (
        conn.execute(
            text("""
            SELECT c.IdCuenta,c.IdCliente,c.Estado,c.Saldo,c.SaldoRetenido,
                   c.MontoAperturaAplicado,s.IdSubProducto,cl.TipoCliente,cl.Estado AS EstadoCliente,
                   CASE WHEN p.Estado='A' AND p.EstadoProducto='Activo'
                          AND s.Estado='A' AND s.EstadoSubProducto='Activo'
                        THEN 1 ELSE 0 END AS ProductoActivo
            FROM Cuentas.Cuenta AS c WITH (UPDLOCK,HOLDLOCK)
            JOIN Clientes.Cliente AS cl WITH (HOLDLOCK) ON cl.IdCliente=c.IdCliente
            JOIN ProductosFinancieros.SubProducto AS s WITH (HOLDLOCK) ON s.IdSubProducto=c.IdSubProducto
            JOIN ProductosFinancieros.Producto AS p WITH (HOLDLOCK) ON p.IdProducto=s.IdProducto
            JOIN ProductosFinancieros.TipoProducto AS t WITH (HOLDLOCK) ON t.IdTipoProducto=p.IdTipoProducto
            WHERE c.IdCuenta=:cuenta
              AND (CAST(:agencia AS char(3)) IS NULL OR c.IdAgencia=:agencia)
              AND t.Codigo='CERTIFICADO_APORTACION' AND s.CodigoSubProducto='APO001-STD'
        """),
            parametros,
        )
        .mappings()
        .first()
    )
    if fila is None or (bloquear_titular and fila["IdCliente"] != titular):
        raise problema(
            404,
            "CUENTA_NO_ENCONTRADA",
            "No existe la cuenta de certificados en la agencia.",
        )
    return dict(fila)


_CUENTA = TableClause(
    "Cuenta",
    column("IdEntidad"),
    column("IdCliente"),
    column("IdSubProducto"),
    column("Saldo"),
    schema="Cuentas",
)
_SUBPRODUCTO = TableClause(
    "SubProducto",
    column("IdSubProducto"),
    column("CodigoSubProducto"),
    schema="ProductosFinancieros",
)


def total_aportes_cliente(conn: Connection, id_cliente: int) -> Decimal:
    """Aportes del cliente en todas sus cuentas de certificados, de cualquier agencia.
    Con el cliente bloqueado, dos aportes simultáneos ven el total uno del otro."""
    total = conn.execute(
        select(func.sum(_CUENTA.c.Saldo))
        .join(_SUBPRODUCTO, _SUBPRODUCTO.c.IdSubProducto == _CUENTA.c.IdSubProducto)
        .where(
            _CUENTA.c.IdEntidad == id_actual(),
            _CUENTA.c.IdCliente == id_cliente,
            _SUBPRODUCTO.c.CodigoSubProducto == "APO001-STD",
        )
    ).scalar()
    return total if total is not None else Decimal("0.00")


def cierre_anterior(
    conn: Connection, fecha: date, *, anual: bool
) -> tuple[int, int] | None:
    fila = conn.execute(
        text("""
            SELECT TOP (1) Anio, Mes
            FROM Contabilidad.PeriodoContable
            WHERE Estado='CERRADO' AND EOMONTH(DATEFROMPARTS(Anio,Mes,1))<:fecha
              AND (:anual=0 OR (Anio=:anio AND Mes=12))
            ORDER BY Anio DESC, Mes DESC
        """),
        {"fecha": fecha, "anual": anual, "anio": fecha.year - 1},
    ).first()
    return (int(fila.Anio), int(fila.Mes)) if fila else None


def grupo_capital(
    conn: Connection, fecha: date, *, validar_imputacion: bool
) -> int | None:
    """Resuelve CAPITAL en el cat?logo institucional del segmento configurado."""
    entidad = obtener_entidad(conn)
    # El historial manda sobre la ficha y se mira a la fecha del corte
    if entidad is None or (
        segmento.vigente(conn, fecha) or entidad["segmento"]
    ) not in (1, 2, 3, 4, 5):
        return None
    subproducto = conn.scalar(
        text("""
        SELECT s.IdSubProducto
        FROM ProductosFinancieros.SubProducto s
        JOIN ProductosFinancieros.Producto p ON p.IdProducto=s.IdProducto
        JOIN ProductosFinancieros.TipoProducto t ON t.IdTipoProducto=p.IdTipoProducto
        WHERE s.CodigoSubProducto='APO001-STD' AND t.Codigo='CERTIFICADO_APORTACION'
    """)
    )
    if subproducto is None:
        return None
    _, mapeos = cuentas_producto.resolver(conn, subproducto, fecha)
    capital = next((m for m in mapeos if m["CodigoRol"] == "CAPITAL"), None)
    if capital is None or capital["Cuenta"] is None:
        return None
    base = capital["CuentaBase"]
    asignada = capital["Cuenta"]
    if not base or not asignada["CodigoCuenta"].startswith(base):
        return None
    cuenta_id = asignada["IdCuentaContable"]

    filas = (
        conn.execute(
            text("""
        WITH arbol AS (
            SELECT IdCuentaContable, IdCuentaSuperior, CodigoCuenta, Estado, EsImputable,
                   Naturaleza, 0 AS Distancia
            FROM Contabilidad.CuentasContables WHERE IdCuentaContable=:cuenta
            UNION ALL
            SELECT p.IdCuentaContable, p.IdCuentaSuperior, p.CodigoCuenta, p.Estado,
                   p.EsImputable, p.Naturaleza, h.Distancia+1
            FROM Contabilidad.CuentasContables p JOIN arbol h ON h.IdCuentaSuperior=p.IdCuentaContable
            WHERE h.Distancia<9
        )
        SELECT a.*, CASE WHEN EXISTS (
            SELECT 1 FROM Contabilidad.CuentasContables h WHERE h.IdCuentaSuperior=a.IdCuentaContable
        ) THEN 1 ELSE 0 END AS TieneHijas
        FROM arbol a ORDER BY Distancia
    """),
            {"cuenta": cuenta_id},
        )
        .mappings()
        .all()
    )
    if not filas or (
        validar_imputacion and not cuenta_imputable_ordinaria(dict(filas[0]))
    ):
        return None
    for fila in filas:
        codigo = fila["CodigoCuenta"]
        if (
            codigo == base[:4]
            and len(codigo) == 4
            and codigo.startswith("3")
            and fila["Naturaleza"] == "ACREEDORA"
        ):
            return int(fila["IdCuentaContable"])
    return None


def producto_vinculado(conn: Connection, id_cliente: int, codigos: list[str]) -> bool:
    if not codigos:
        return False
    return bool(
        conn.execute(
            text("""
            SELECT 1 WHERE EXISTS (
                SELECT 1 FROM Cuentas.Cuenta c WITH (UPDLOCK,HOLDLOCK)
                JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=c.IdSubProducto
                WHERE c.IdCliente=:cliente AND c.Estado NOT IN ('Cerrada','Anulada')
                  AND s.CodigoSubProducto IN :codigos
            ) OR EXISTS (
                SELECT 1 FROM Tarjeta.Tarjeta t WITH (UPDLOCK,HOLDLOCK)
                JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=t.IdSubProducto
                WHERE t.IdCliente=:cliente AND t.Estado NOT IN ('Cancelada','Cerrada','Anulada','Vencida')
                  AND s.CodigoSubProducto IN :codigos
            ) OR EXISTS (
                SELECT 1 FROM Credito.CreditoSolicitud c WITH (UPDLOCK,HOLDLOCK)
                JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=c.IdSubProducto
                WHERE c.IdCliente=:cliente AND s.CodigoSubProducto IN :codigos
                  AND (
                      (c.Estado='APROBADA' AND NOT EXISTS (
                          SELECT 1 FROM Credito.CreditoDesembolso d WITH (HOLDLOCK)
                          WHERE d.IdSolicitud=c.IdSolicitud AND d.Estado IN ('DESEMBOLSADO','REVERSADO')
                      )) OR EXISTS (
                          SELECT 1 FROM Credito.Credito v WITH (HOLDLOCK)
                          WHERE v.IdSolicitud=c.IdSolicitud AND v.Estado IN ('Vigente','Vencido')
                      )
                  )
            )
        """).bindparams(bindparam("codigos", expanding=True)),
            {"cliente": id_cliente, "codigos": codigos},
        ).scalar()
    )


def retenciones_activas(conn: Connection, id_cuenta: int) -> bool:
    return bool(
        conn.execute(
            text("""
            SELECT TOP (1) 1 FROM Cuentas.Retencion WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCuenta=:cuenta AND Estado='Activa'
        """),
            {"cuenta": id_cuenta},
        ).scalar()
    )


def redencion(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    fila = (
        conn.execute(
            text("""
            SELECT IdRedencion, Causa, MontoAportes, MontoDeudas, MontoNeto, MontoPagado,
                   IdSolicitud, FechaAprobacion
            FROM Cuentas.RedencionAportes WITH (UPDLOCK,HOLDLOCK)
            WHERE IdCuenta=:cuenta
        """),
            {"cuenta": id_cuenta},
        )
        .mappings()
        .first()
    )
    return dict(fila) if fila is not None else None


def guardar_redencion(
    conn: Connection,
    cuenta: int,
    solicitud: int,
    causa: str,
    aportes: Decimal,
    deudas: Decimal,
    fecha: date,
) -> None:
    conn.execute(
        text("""
            INSERT Cuentas.RedencionAportes
                (IdCuenta,IdSolicitud,Causa,MontoAportes,MontoDeudas,FechaAprobacion)
            VALUES (:cuenta,:solicitud,:causa,:aportes,:deudas,:fecha)
        """),
        {
            "cuenta": cuenta,
            "solicitud": solicitud,
            "causa": causa,
            "aportes": aportes,
            "deudas": deudas,
            "fecha": fecha,
        },
    )


def bloquear_anio(conn: Connection, anio: int) -> None:
    resultado = conn.execute(
        text(f"""
            SET NOCOUNT ON;
            {declarar_recurso(":recurso")}
            DECLARE @resultado int;
            EXEC @resultado=sys.sp_getapplock @Resource=@recurso,@LockMode='Exclusive',
                 @LockOwner='Transaction',@LockTimeout=5000;
            SELECT @resultado;
        """),
        {"recurso": f"E609:REDENCION:{anio}"},
    ).scalar_one()
    if resultado < 0:
        raise problema(
            409,
            "REDENCION_EN_PROCESO",
            "La redención está en proceso. Vuelva a consultar.",
        )


def fecha_asamblea(conn: Connection, ejercicio: int) -> date | None:
    return conn.execute(
        text(
            "SELECT FechaAprobacion FROM Contabilidad.AprobacionEstados WHERE AnioEjercicio=:anio"
        ),
        {"anio": ejercicio},
    ).scalar_one_or_none()


def guardar_asamblea(conn: Connection, ejercicio: int, fecha: date, actor: int) -> None:
    conn.execute(
        text("""
            INSERT Contabilidad.AprobacionEstados (AnioEjercicio,FechaAprobacion,RegistradoPor)
            VALUES (:anio,:fecha,:actor)
        """),
        {"anio": ejercicio, "fecha": fecha, "actor": actor},
    )


def asignaciones_pendientes(
    conn: Connection, anio: int, fecha: date
) -> list[dict[str, Any]]:
    return [
        dict(fila)
        for fila in conn.execute(
            text("""
            SELECT TOP (10001) r.IdRedencion, r.MontoNeto-r.MontoPagado AS Pendiente
            FROM Cuentas.RedencionAportes r WITH (UPDLOCK,HOLDLOCK)
            WHERE r.Causa='RetiroVoluntario' AND r.FechaAprobacion<=:fecha
              AND r.MontoDeudas=0 AND r.MontoNeto>r.MontoPagado AND NOT EXISTS (
                  SELECT 1 FROM Cuentas.AsignacionRedencion a
                  WHERE a.IdRedencion=r.IdRedencion AND a.Anio=:anio
              )
            ORDER BY r.IdRedencion
        """),
            {"anio": anio, "fecha": fecha},
        ).mappings()
    ]


def total_anual(conn: Connection, anio: int, *, pagado: bool = False) -> Decimal:
    return conn.execute(
        text("""
            SELECT COALESCE(SUM(CASE WHEN :pagado=1 THEN a.MontoPagado ELSE a.MontoAsignado END),0)
            FROM Cuentas.AsignacionRedencion a
            WHERE a.Anio=:anio
        """),
        {"anio": anio, "pagado": pagado},
    ).scalar_one()


def distribucion_anual(conn: Connection, anio: int) -> list[dict[str, Any]]:
    return [
        dict(fila)
        for fila in conn.execute(
            text("""
                SELECT c.IdAgencia AS id_agencia, COUNT(*) AS solicitudes,
                       SUM(a.MontoAsignado) AS asignado, SUM(a.MontoPagado) AS pagado
                FROM Cuentas.AsignacionRedencion a
                JOIN Cuentas.RedencionAportes r ON r.IdRedencion=a.IdRedencion
                JOIN Cuentas.Cuenta c ON c.IdCuenta=r.IdCuenta
                WHERE a.Anio=:anio
                GROUP BY c.IdAgencia ORDER BY c.IdAgencia
            """),
            {"anio": anio},
        ).mappings()
    ]


def guardar_asignaciones(conn: Connection, asignaciones: list[dict[str, Any]]) -> None:
    if asignaciones:
        conn.execute(
            text("""
                INSERT Cuentas.AsignacionRedencion (IdRedencion,Anio,MontoAsignado)
                VALUES (:redencion,:anio,:monto)
            """),
            asignaciones,
        )


def disponible_redencion(conn: Connection, id_redencion: int, anio: int) -> Decimal:
    saldo = conn.execute(
        text("""
            SELECT MontoAsignado-MontoPagado FROM Cuentas.AsignacionRedencion
            WHERE IdRedencion=:redencion AND Anio=:anio
        """),
        {"redencion": id_redencion, "anio": anio},
    ).scalar_one_or_none()
    return saldo if saldo is not None else Decimal(0)


def ampliar_asignacion(
    conn: Connection, id_redencion: int, anio: int, monto: Decimal
) -> None:
    """Con el tope apagado registra el importe para conservar el total anual pagado."""
    conn.execute(
        text("""
            UPDATE Cuentas.AsignacionRedencion
            SET MontoAsignado=CASE WHEN MontoAsignado-MontoPagado<:monto
                                  THEN MontoPagado+:monto ELSE MontoAsignado END
            WHERE IdRedencion=:redencion AND Anio=:anio;
            IF @@ROWCOUNT=0
                INSERT Cuentas.AsignacionRedencion (IdRedencion,Anio,MontoAsignado)
                VALUES (:redencion,:anio,:monto);
        """),
        {"redencion": id_redencion, "anio": anio, "monto": monto},
    )


def registrar_pago(
    conn: Connection,
    id_redencion: int,
    id_transaccion: int,
    monto: Decimal,
    anio: int,
    *,
    sujeto_a_tope: bool,
) -> None:
    conn.execute(
        text("""
            IF NOT EXISTS (
                SELECT 1 FROM Transacciones.Transaccion t
                JOIN Cuentas.RedencionAportes r ON r.IdCuenta=t.IdCuenta
                WHERE t.IdTransaccion=:transaccion AND r.IdRedencion=:redencion
                  AND t.Estado='Completada' AND t.Monto=:monto
                  AND t.TipoTransaccion='Redencion_Certificado'
                  AND EXISTS (SELECT 1 FROM Cuentas.MovimientoTransaccion m
                              WHERE m.IdTransaccion=t.IdTransaccion AND m.IdCuenta=r.IdCuenta
                                AND m.Monto=:monto AND m.TipoMovimiento='D')
                  AND EXISTS (SELECT 1 FROM Contabilidad.AsientoContable a
                              WHERE a.IdTransaccion=t.IdTransaccion AND a.Estado='CONTABILIZADO')
            )
                THROW 57792,'La redención requiere movimiento y asiento contabilizados.',1;
            INSERT Cuentas.PagoRedencion (IdTransaccion,IdRedencion,Anio,Monto)
            VALUES (:transaccion,:redencion,:anio,:monto);
            UPDATE Cuentas.RedencionAportes SET MontoPagado=MontoPagado+:monto
            WHERE IdRedencion=:redencion;
            IF :sujeto_a_tope=1
            BEGIN
                UPDATE Cuentas.AsignacionRedencion SET MontoPagado=MontoPagado+:monto
                WHERE IdRedencion=:redencion AND Anio=:anio;
                IF @@ROWCOUNT<>1 THROW 57792,'Falta la asignación anual de la redención.',1;
            END
        """),
        {
            "redencion": id_redencion,
            "transaccion": id_transaccion,
            "anio": anio,
            "monto": monto,
            "sujeto_a_tope": sujeto_a_tope,
        },
    )
