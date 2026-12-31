from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, text

from app.core.database.entidad import declarar_recurso
from app.core.database.procedimientos import ejecutar_con_salidas


def _one(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    fila = conn.execute(text(sql), params or {}).mappings().first()
    return dict(fila) if fila else None


def obtener_por_fecha(conn: Connection, fecha: date) -> dict[str, Any] | None:
    """Fila del calendario contable de un día calendario, o None si no está cargado."""
    return _one(
        conn,
        """
        SELECT IdFechaContable AS id_fecha_contable,
               Fecha           AS fecha,
               EsDiaContable   AS es_dia_contable,
               EsFeriado       AS es_feriado,
               EsFinDeSemana   AS es_fin_de_semana,
               HoraCorte       AS hora_corte
        FROM Contabilidad.FechaContable
        WHERE Fecha = :fecha
        """,
        {"fecha": fecha},
    )


def obtener_por_id(conn: Connection, id_fecha_contable: int) -> dict[str, Any] | None:
    """Fila del calendario contable por su IdFechaContable, o None si no existe."""
    return _one(
        conn,
        """
        SELECT IdFechaContable AS id_fecha_contable,
               Fecha           AS fecha,
               EsDiaContable   AS es_dia_contable,
               EsFeriado       AS es_feriado,
               EsFinDeSemana   AS es_fin_de_semana,
               HoraCorte       AS hora_corte
        FROM Contabilidad.FechaContable
        WHERE IdFechaContable = :id_fecha_contable
        """,
        {"id_fecha_contable": id_fecha_contable},
    )


def id_fecha_contable(conn: Connection, fecha_hora: datetime) -> int | None:
    """IdFechaContable de una operación, según Contabilidad.fn_IdFechaContable.

    La regla (corte 19:00, fines de semana, feriados) vive en la función de la DB
    y NO se reimplementa aquí. Devuelve None si el calendario no cubre la fecha.
    """
    fila = _one(
        conn,
        """
        SELECT Contabilidad.fn_IdFechaContable(CAST(:fecha_hora AS datetime2))
               AS id_fecha_contable
        """,
        {"fecha_hora": fecha_hora},
    )
    return fila["id_fecha_contable"] if fila else None


def fecha_de_transaccion(conn: Connection, id_transaccion: int) -> int:
    """IdFechaContable con el que se registró la transacción."""
    return conn.execute(
        text(
            "SELECT IdFechaContable FROM Transacciones.Transaccion WHERE IdTransaccion=:id"
        ),
        {"id": id_transaccion},
    ).scalar_one()


def listar_cuentas_contables(
    conn: Connection, q: str | None, imputable: bool | None
) -> list[dict[str, Any]]:
    """Plan de cuentas (CON-03) ordenado por código; filtros opcionales.

    `q` busca por código o nombre (sin distinguir mayúsculas; % y _ se toman
    literales). TipoCuenta es una columna calculada de CuentasContables a partir
    de Contabilidad.ElementoCUC, por eso no hace falta el JOIN.
    """
    sql = """
        SELECT IdCuentaContable AS id_cuenta_contable,
               CodigoCuenta     AS codigo_cuenta,
               NombreCuenta     AS nombre_cuenta,
               Naturaleza       AS naturaleza,
               TipoCuenta       AS tipo_cuenta,
               IdCuentaSuperior AS id_cuenta_superior,
               EsImputable      AS es_imputable,
               SoloAutomatica   AS solo_automatica,
               Saldo            AS saldo,
               Estado           AS estado
        FROM Contabilidad.CuentasContables
        WHERE 1 = 1
    """
    params: dict[str, Any] = {}
    if q is not None:
        sql += """
          AND (CodigoCuenta LIKE :patron ESCAPE '\\'
               OR NombreCuenta LIKE :patron ESCAPE '\\')
        """
        escapado = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params["patron"] = f"%{escapado}%"
    if imputable is not None:
        sql += " AND EsImputable = :imputable"
        params["imputable"] = 1 if imputable else 0
    sql += " ORDER BY CodigoCuenta"
    return [dict(f) for f in conn.execute(text(sql), params).mappings().all()]


# #206 · Alta y cambio de estado de cuentas contables
# CodigoElemento y TipoCuenta son columnas calculadas de LEFT(CodigoCuenta, 1): la
# hija los hereda del padre porque su código empieza con el del padre. No se insertan.

_CUENTA = """
    SELECT IdCuentaContable  AS id_cuenta_contable,
           CodigoCuenta      AS codigo_cuenta,
           NombreCuenta      AS nombre_cuenta,
           Naturaleza        AS naturaleza,
           TipoCuenta        AS tipo_cuenta,
           IdCuentaSuperior  AS id_cuenta_superior,
           EsImputable       AS es_imputable,
           SoloAutomatica    AS solo_automatica,
           Saldo             AS saldo,
           Estado            AS estado,
           EsCuentaValuacion AS es_cuenta_valuacion
    FROM Contabilidad.CuentasContables
"""


def obtener_cuenta(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    """Una cuenta por id, o None. Sin bloqueo: para leer después de escribir."""
    return _one(conn, _CUENTA + " WHERE IdCuentaContable = :id", {"id": id_cuenta})


def bloquear_cuenta(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    """Una cuenta por id, bloqueada hasta el fin de la transacción (UPDLOCK,
    HOLDLOCK): nadie cambia su saldo, estado o hijas mientras se valida."""
    return _one(
        conn,
        _CUENTA + " WITH (UPDLOCK, HOLDLOCK) WHERE IdCuentaContable = :id",
        {"id": id_cuenta},
    )


def existe_codigo(conn: Connection, codigo: str) -> bool:
    """Si ya hay una cuenta con ese código. HOLDLOCK bloquea el rango del índice
    único hasta el commit, así otra transacción no inserta el mismo código entre
    esta lectura y el INSERT (si igual choca, el índice único responde 2601/2627)."""
    fila = _one(
        conn,
        """
        SELECT 1 AS existe
        FROM Contabilidad.CuentasContables WITH (UPDLOCK, HOLDLOCK)
        WHERE CodigoCuenta = :codigo
        """,
        {"codigo": codigo},
    )
    return fila is not None


def tiene_hijas(conn: Connection, id_cuenta: int) -> bool:
    fila = _one(
        conn,
        """
        SELECT TOP (1) 1 AS existe FROM Contabilidad.CuentasContables WITH (HOLDLOCK)
        WHERE IdCuentaSuperior = :id
        """,
        {"id": id_cuenta},
    )
    return fila is not None


def tiene_movimientos(conn: Connection, id_cuenta: int) -> bool:
    """Si la cuenta tiene filas en MovimientosContables. HOLDLOCK bloquea el rango
    de IX_MovimientosContables_Cuenta hasta el commit: nadie registra un movimiento
    en la cuenta entre esta lectura y el cambio de EsImputable."""
    fila = _one(
        conn,
        """
        SELECT TOP (1) 1 AS existe
        FROM Contabilidad.MovimientosContables WITH (HOLDLOCK)
        WHERE IdCuentaContable = :id
        """,
        {"id": id_cuenta},
    )
    return fila is not None


def desmarcar_imputable(conn: Connection, id_cuenta: int) -> int:
    """Pone EsImputable = 0 y FechaModificacion (hora de Ecuador); filas afectadas."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.CuentasContables
            SET EsImputable = 0,
                FechaModificacion = CONVERT(
                    datetime2,
                    SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'
                )
            WHERE IdCuentaContable = :id AND EsImputable = 1
            """
        ),
        {"id": id_cuenta},
    )
    return resultado.rowcount


def insertar_cuenta(conn: Connection, datos: dict[str, Any]) -> int:
    """Inserta la cuenta con Estado = 1 y Saldo = 0; devuelve su IdCuentaContable.

    `datos`: codigo, nombre, naturaleza, id_superior, imputable, valuacion.
    La tabla tiene el trigger trg_CuentasContables_PadreNoImputable: SQL Server no
    admite OUTPUT sin INTO sobre una tabla con triggers (error 334), por eso el id
    pasa por una variable de tabla.
    """
    return int(
        conn.execute(
            text(
                """
                SET NOCOUNT ON;
                DECLARE @ids TABLE (IdCuentaContable int);
                INSERT INTO Contabilidad.CuentasContables
                    (CodigoCuenta, NombreCuenta, Naturaleza, IdCuentaSuperior,
                     Saldo, Estado, EsImputable, EsCuentaValuacion)
                OUTPUT INSERTED.IdCuentaContable INTO @ids
                VALUES (:codigo, :nombre, :naturaleza, :id_superior,
                        0, 1, :imputable, :valuacion);
                SELECT IdCuentaContable FROM @ids;
                """
            ),
            datos,
        ).scalar_one()
    )


def actualizar_estado_cuenta(conn: Connection, id_cuenta: int, activa: bool) -> int:
    """Cambia el bit Estado y FechaModificacion (hora de Ecuador); filas afectadas."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.CuentasContables
            SET Estado = :estado,
                FechaModificacion = CONVERT(
                    datetime2,
                    SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'
                )
            WHERE IdCuentaContable = :id
            """
        ),
        {"id": id_cuenta, "estado": 1 if activa else 0},
    )
    return resultado.rowcount


# CON-03 eliminar · Borrado físico de una cuenta creada por error y nunca usada.
# Orden de bloqueo igual que el alta: primero la cuenta superior y luego la hija. Así
# un alta bajo el mismo padre y una baja no se bloquean en cruz.


def cuenta_superior_de(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    """IdCuentaSuperior de la cuenta, sin bloqueo (solo para saber qué padre bloquear
    primero; la jerarquía de una cuenta no se edita). None si la cuenta no existe."""
    return _one(
        conn,
        """
        SELECT IdCuentaSuperior AS id_cuenta_superior
        FROM Contabilidad.CuentasContables
        WHERE IdCuentaContable = :id
        """,
        {"id": id_cuenta},
    )


def bloquear_cuenta_baja(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    """La cuenta a borrar, bloqueada hasta el fin de la transacción, con lo que
    deciden las reglas de la baja. None si no existe."""
    return _one(
        conn,
        """
        SELECT IdCuentaContable    AS id_cuenta_contable,
               CodigoCuenta        AS codigo_cuenta,
               IdCuentaSuperior    AS id_cuenta_superior,
               Saldo               AS saldo,
               EsCatalogoRegulador AS es_catalogo_regulador
        FROM Contabilidad.CuentasContables WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCuentaContable = :id
        """,
        {"id": id_cuenta},
    )


# Tablas que impiden borrar la cuenta, con las FK de la base. Las que no se crean en
# todas las bases (o llegan con otra rama, como AsientoManualLinea del #554) se
# consultan solo si existen. No hace falta SQL dinámico: con la tabla ausente, la
# consulta del IF interior queda con resolución diferida y nunca se ejecuta.
#   En uso: MovimientosContables, AsientoManualLinea (borradores de asientos
#   manuales) y Boveda.SolicitudMovimientoBoveda (cuenta de tránsito).
#   Parametrizada: PlantillaAsientoDetalle, PlantillaBoveda (débito y crédito),
#   CuentaProducto, Credito.Seguro, Credito.Impuesto, Transacciones.CategoriaServicio
#   y E201.LineaReclasificacion.
_USOS_CUENTA = """
    SET NOCOUNT ON;
    DECLARE @EnUso bit = 0, @Parametrizada bit = 0;

    IF EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables
               WHERE IdCuentaContable = :id)
        SET @EnUso = 1;
    IF @EnUso = 0 AND OBJECT_ID(N'Contabilidad.AsientoManualLinea', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Contabilidad.AsientoManualLinea
                   WHERE IdCuentaContable = :id)
            SET @EnUso = 1;
    END
    IF @EnUso = 0 AND OBJECT_ID(N'Boveda.SolicitudMovimientoBoveda', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Boveda.SolicitudMovimientoBoveda
                   WHERE IdCuentaTransito = :id)
            SET @EnUso = 1;
    END

    IF OBJECT_ID(N'Contabilidad.PlantillaAsientoDetalle', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Contabilidad.PlantillaAsientoDetalle
                   WHERE IdCuentaContable = :id)
            SET @Parametrizada = 1;
    END
    IF @Parametrizada = 0 AND OBJECT_ID(N'Contabilidad.PlantillaBoveda', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Contabilidad.PlantillaBoveda
                   WHERE IdCuentaDebito = :id OR IdCuentaCredito = :id)
            SET @Parametrizada = 1;
    END
    IF @Parametrizada = 0 AND OBJECT_ID(N'Contabilidad.CuentaProducto', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Contabilidad.CuentaProducto
                   WHERE IdCuentaContable = :id)
            SET @Parametrizada = 1;
    END
    IF @Parametrizada = 0 AND OBJECT_ID(N'Credito.Seguro', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Credito.Seguro WHERE IdCuentaContable = :id)
            SET @Parametrizada = 1;
    END
    IF @Parametrizada = 0 AND OBJECT_ID(N'Credito.Impuesto', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Credito.Impuesto WHERE IdCuentaContable = :id)
            SET @Parametrizada = 1;
    END
    IF @Parametrizada = 0
       AND OBJECT_ID(N'Transacciones.CategoriaServicio', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM Transacciones.CategoriaServicio
                   WHERE IdCuentaContable = :id)
            SET @Parametrizada = 1;
    END
    IF @Parametrizada = 0 AND OBJECT_ID(N'E201.LineaReclasificacion', N'U') IS NOT NULL
    BEGIN
        IF EXISTS (SELECT 1 FROM E201.LineaReclasificacion
                   WHERE IdCuentaContable = :id)
            SET @Parametrizada = 1;
    END

    SELECT @EnUso AS en_uso, @Parametrizada AS parametrizada;
"""


def usos_cuenta(conn: Connection, id_cuenta: int) -> dict[str, bool]:
    """Si la cuenta tiene movimientos o asientos (`en_uso`) y si alguna
    parametrización la usa (`parametrizada`). Sin bloqueo propio: la fila de la
    cuenta ya está bloqueada y, si otra transacción la referencia mientras tanto, la
    FK hace fallar el DELETE (547)."""
    fila = conn.execute(text(_USOS_CUENTA), {"id": id_cuenta}).mappings().one()
    return {
        "en_uso": bool(fila["en_uso"]),
        "parametrizada": bool(fila["parametrizada"]),
    }


def eliminar_cuenta(conn: Connection, id_cuenta: int) -> int:
    """Borra la fila de la cuenta; filas afectadas."""
    resultado = conn.execute(
        text("DELETE FROM Contabilidad.CuentasContables WHERE IdCuentaContable = :id"),
        {"id": id_cuenta},
    )
    return resultado.rowcount


def marcar_imputable(conn: Connection, id_cuenta: int) -> int:
    """Pone EsImputable = 1 si la cuenta ya no tiene hijas (contrario de
    desmarcar_imputable); FechaModificacion en hora de Ecuador. Filas afectadas."""
    resultado = conn.execute(
        text(
            """
            UPDATE c
            SET EsImputable = 1,
                FechaModificacion = CONVERT(
                    datetime2,
                    SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'
                )
            FROM Contabilidad.CuentasContables AS c
            WHERE c.IdCuentaContable = :id AND c.EsImputable = 0
              AND NOT EXISTS (
                  SELECT 1 FROM Contabilidad.CuentasContables AS h WITH (HOLDLOCK)
                  WHERE h.IdCuentaSuperior = c.IdCuentaContable
              )
            """
        ),
        {"id": id_cuenta},
    )
    return resultado.rowcount


# CON-04 / CON-05 · Asientos contables

# Lista blanca del sort de CON-04: campo del contrato -> columna. Solo estos nombres
# de columna y los literales ASC/DESC llegan al ORDER BY; nunca texto del cliente.
ORDEN_ASIENTOS = {
    "fechaAsiento": "FechaAsiento",
    "numeroAsiento": "NumeroAsiento",
    "idAsientoContable": "IdAsientoContable",
    # Alias del SELECT: ordena por el total que se muestra (el del borrador incluido)
    "totalDebito": "total_debito",
    "estado": "Estado",
    "origen": "Origen",
}

# E4-04: un asiento manual que no está CONTABILIZADO ni REVERSADO (BORRADOR,
# PENDIENTE_APROBACION o ANULADO) tiene la cabecera en 0/0 y sus líneas en
# AsientoManualLinea; sus totales salen de esas líneas. El resto, de la cabecera.
# Misma regla que service.lineas_de_borrador para el detalle de CON-05.
_ASIENTO_COLUMNAS = """
    SELECT IdAsientoContable  AS id_asiento_contable,
           NumeroAsiento      AS numero_asiento,
           FechaAsiento       AS fecha_asiento,
           IdTipoAsiento      AS id_tipo_asiento,
           Origen             AS origen,
           Concepto           AS concepto,
           COALESCE(b.BorradorDebito, TotalDebito)   AS total_debito,
           COALESCE(b.BorradorCredito, TotalCredito) AS total_credito,
           Estado             AS estado,
           IdAsientoReversion AS id_asiento_reversion,
           IdAgencia          AS id_agencia
"""
# FROM común de la página y del resumen (#452): el resumen y el filtro de montos usan
# el mismo total que se muestra, el del borrador incluido.
_ASIENTO_DESDE = """
    FROM Contabilidad.AsientoContable a
    OUTER APPLY (
        SELECT SUM(CASE WHEN l.TipoMovimiento = 'DEBITO' THEN l.Monto ELSE 0 END)
                   AS BorradorDebito,
               SUM(CASE WHEN l.TipoMovimiento = 'CREDITO' THEN l.Monto ELSE 0 END)
                   AS BorradorCredito
        FROM Contabilidad.AsientoManualLinea l
        WHERE l.IdAsientoContable = a.IdAsientoContable
          AND a.Origen = 'MANUAL'
          AND a.Estado NOT IN ('CONTABILIZADO', 'REVERSADO')
    ) b
"""
_ASIENTO = _ASIENTO_COLUMNAS + _ASIENTO_DESDE

# Las líneas de un asiento están en MovimientosContables; las de un manual sin
# contabilizar, en AsientoManualLinea (misma regla que el OUTER APPLY de arriba).
_TOCA_CUENTA = """(
    EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m
            WHERE m.IdAsientoContable = a.IdAsientoContable
              AND m.IdCuentaContable = :id_cuenta_contable)
    OR (a.Origen = 'MANUAL' AND a.Estado NOT IN ('CONTABILIZADO', 'REVERSADO')
        AND EXISTS (SELECT 1 FROM Contabilidad.AsientoManualLinea l
                    WHERE l.IdAsientoContable = a.IdAsientoContable
                      AND l.IdCuentaContable = :id_cuenta_contable))
)"""

# Filtros de CON-04: parámetro -> condición. Todos se combinan con AND.
_FILTROS_ASIENTOS = {
    "fecha_desde": "a.FechaAsiento >= :fecha_desde",
    "fecha_hasta": "a.FechaAsiento <= :fecha_hasta",
    "origen": "a.Origen = :origen",
    "id_agencia": "a.IdAgencia = :id_agencia",
    "estado": "a.Estado = :estado",
    "numero_asiento": "a.NumeroAsiento = :numero_asiento",
    "id_usuario": "a.IdUsuarioCreacion = :id_usuario",
    # Asientos con al menos una línea en la cuenta
    "id_cuenta_contable": _TOCA_CUENTA,
    # La transacción está en cada línea (es la que muestra CON-05)
    "id_transaccion": (
        "EXISTS (SELECT 1 FROM Contabilidad.MovimientosContables m"
        " WHERE m.IdAsientoContable = a.IdAsientoContable"
        " AND m.IdTransaccion = :id_transaccion)"
    ),
    # Sobre el totalDebito que se muestra
    "monto_min": "COALESCE(b.BorradorDebito, a.TotalDebito) >= :monto_min",
    "monto_max": "COALESCE(b.BorradorDebito, a.TotalDebito) <= :monto_max",
}

# Resumen de CON-04 (#452): `total` cuenta todo lo filtrado (paginación); `cantidad`
# y los totales del periodo dejan fuera los ANULADO.
_RESUMEN_ASIENTOS = """
    SELECT COUNT(*) AS total,
           COUNT(CASE WHEN a.Estado <> 'ANULADO' THEN 1 END) AS cantidad,
           ISNULL(SUM(CASE WHEN a.Estado <> 'ANULADO'
                           THEN COALESCE(b.BorradorDebito, a.TotalDebito) END), 0)
               AS total_debito_periodo,
           ISNULL(SUM(CASE WHEN a.Estado <> 'ANULADO'
                           THEN COALESCE(b.BorradorCredito, a.TotalCredito) END), 0)
               AS total_credito_periodo
"""


def listar_asientos(
    conn: Connection,
    filtros: dict[str, Any],
    page: int,
    page_size: int,
    campo: str,
    direccion: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Página de asientos (CON-04) y el resumen de todo lo que cumple los filtros.

    `filtros` trae las claves de _FILTROS_ASIENTOS (None = sin filtro). `campo` debe
    estar en ORDEN_ASIENTOS; el desempate es IdAsientoContable DESC. El resumen trae
    total, cantidad, total_debito_periodo y total_credito_periodo.
    """
    params = {k: v for k, v in filtros.items() if v is not None}
    where = "".join(f" AND {_FILTROS_ASIENTOS[k]}" for k in params)
    where = " WHERE 1 = 1" + where
    # SQL dinámico seguro: `where` solo se arma con fragmentos fijos de
    # _FILTROS_ASIENTOS (las claves vienen del servicio, no del cliente) y los
    # valores de los filtros van como parámetros enlazados, nunca en el texto.
    sql_resumen = _RESUMEN_ASIENTOS + _ASIENTO_DESDE + where  # nosec B608  # NOSONAR
    resumen = dict(conn.execute(text(sql_resumen), params).mappings().one())
    columna = ORDEN_ASIENTOS[campo]
    orden = "ASC" if direccion == "asc" else "DESC"
    desempate = "" if campo == "idAsientoContable" else ", IdAsientoContable DESC"
    # Igual que arriba: `where` solo tiene fragmentos fijos de _FILTROS_ASIENTOS y
    # los valores van parametrizados. El ORDER BY usa columnas de ORDEN_ASIENTOS y
    # los literales ASC/DESC; offset y page_size también son parámetros.
    sql = (
        _ASIENTO
        + where  # nosec B608  # NOSONAR
        + f" ORDER BY {columna} {orden}{desempate}"
        + " OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY"
    )
    filas = conn.execute(
        text(sql),
        {**params, "offset": (page - 1) * page_size, "page_size": page_size},
    ).mappings()
    return [dict(f) for f in filas.all()], resumen


def lineas_libro_diario(
    conn: Connection, filtros: dict[str, Any], limite: int
) -> list[dict[str, Any]]:
    """Libro diario (#455): las líneas de los asientos que cumplen los filtros de
    CON-04, en orden cronológico y hasta `limite` filas. Solo asientos CONTABILIZADO y
    REVERSADO, como el mayor: un borrador todavía no es un registro contable."""
    params = {k: v for k, v in filtros.items() if v is not None}
    where = "".join(f" AND {_FILTROS_ASIENTOS[k]}" for k in params)
    # SQL dinámico seguro: igual que listar_asientos, `where` solo tiene fragmentos
    # fijos de _FILTROS_ASIENTOS y los valores van como parámetros enlazados.
    sql = (
        """
        SELECT a.FechaAsiento        AS fecha_asiento,
               a.NumeroAsiento       AS numero_asiento,
               a.Origen              AS origen,
               a.Estado              AS estado,
               a.Concepto            AS concepto,
               cta.CodigoCuenta      AS codigo_cuenta,
               cta.NombreCuenta      AS nombre_cuenta,
               lin.TipoMovimiento    AS tipo_movimiento,
               lin.Monto             AS monto,
               lin.IdAgencia         AS id_agencia
        """
        + _ASIENTO_DESDE
        + """
        JOIN Contabilidad.MovimientosContables lin
          ON lin.IdAsientoContable = a.IdAsientoContable
        JOIN Contabilidad.CuentasContables cta
          ON cta.IdCuentaContable = lin.IdCuentaContable
        WHERE a.Estado IN ('CONTABILIZADO', 'REVERSADO')
        """
        + where  # nosec B608  # NOSONAR
        + """
        ORDER BY a.FechaAsiento, a.NumeroAsiento, lin.IdMovimientoContable
        OFFSET 0 ROWS FETCH NEXT :limite ROWS ONLY
        """
    )
    filas = conn.execute(text(sql), {**params, "limite": limite}).mappings()
    return [dict(f) for f in filas]


def obtener_asiento(conn: Connection, id_asiento: int) -> dict[str, Any] | None:
    """Cabecera de un asiento (CON-05), o None si no existe."""
    return _one(conn, _ASIENTO + " WHERE IdAsientoContable = :id", {"id": id_asiento})


def registro_asiento(conn: Connection, id_asiento: int) -> dict[str, Any] | None:
    """Quién registró el asiento y cuándo (hora de Ecuador), o None si no existe."""
    return _one(
        conn,
        """
        SELECT IdUsuarioCreacion AS id_usuario, FechaSistema AS fecha_hora
        FROM Contabilidad.AsientoContable
        WHERE IdAsientoContable = :id
        """,
        {"id": id_asiento},
    )


def movimientos_asiento(conn: Connection, id_asiento: int) -> list[dict[str, Any]]:
    """Líneas de un asiento (CON-05) con el código de la cuenta, en orden de registro."""
    sql = """
        SELECT m.IdMovimientoContable AS id_movimiento_contable,
               m.IdCuentaContable     AS id_cuenta_contable,
               c.CodigoCuenta         AS codigo_cuenta,
               m.TipoMovimiento       AS tipo_movimiento,
               m.Monto                AS monto,
               m.IdTransaccion        AS id_transaccion,
               m.IdAgencia            AS id_agencia
        FROM Contabilidad.MovimientosContables m
        JOIN Contabilidad.CuentasContables c
          ON c.IdCuentaContable = m.IdCuentaContable
        WHERE m.IdAsientoContable = :id
        ORDER BY m.IdMovimientoContable
    """
    filas = conn.execute(text(sql), {"id": id_asiento}).mappings().all()
    return [dict(f) for f in filas]


def glosas_asiento(conn: Connection, id_asiento: int) -> dict[int, str]:
    """Glosa por IdMovimientoContable de un asiento manual contabilizado (#456). Va
    aparte de movimientos_asiento, que usan todos los módulos y no necesitan la glosa."""
    filas = conn.execute(
        text(
            """
            SELECT IdMovimientoContable AS id, Glosa AS glosa
            FROM Contabilidad.MovimientosContables
            WHERE IdAsientoContable = :id AND Glosa IS NOT NULL
            """
        ),
        {"id": id_asiento},
    ).mappings()
    return {fila["id"]: fila["glosa"] for fila in filas}


def documento_soporte(conn: Connection, id_asiento: int) -> dict[str, Any] | None:
    """Tipo y número del documento que respalda el asiento (#456), o None."""
    return _one(
        conn,
        """
        SELECT TipoDocumento AS tipo, NumeroDocumento AS numero
        FROM Contabilidad.AsientoDocumentoSoporte
        WHERE IdAsientoContable = :id
        """,
        {"id": id_asiento},
    )


def reemplazar_documento_soporte(
    conn: Connection, id_asiento: int, documento: dict[str, str] | None
) -> None:
    """Deja el documento pedido, o ninguno, en el borrador."""
    conn.execute(
        text(
            "DELETE FROM Contabilidad.AsientoDocumentoSoporte WHERE IdAsientoContable = :id"
        ),
        {"id": id_asiento},
    )
    if documento is None:
        return
    conn.execute(
        text(
            """
            INSERT INTO Contabilidad.AsientoDocumentoSoporte (
                IdAsientoContable, TipoDocumento, NumeroDocumento
            )
            VALUES (:id, :tipo, :numero)
            """
        ),
        {"id": id_asiento, **documento},
    )


def lineas_borrador_manual(conn: Connection, id_asiento: int) -> list[dict[str, Any]]:
    """Líneas de un asiento manual sin contabilizar (CON-05), con la forma de
    movimientos_asiento: el id es el de AsientoManualLinea, sin transacción y con la
    agencia de la cabecera. En el orden en que se registraron."""
    sql = """
        SELECT l.IdAsientoManualLinea AS id_movimiento_contable,
               l.IdCuentaContable     AS id_cuenta_contable,
               c.CodigoCuenta         AS codigo_cuenta,
               l.TipoMovimiento       AS tipo_movimiento,
               l.Monto                AS monto,
               CAST(NULL AS bigint)   AS id_transaccion,
               a.IdAgencia            AS id_agencia,
               l.Glosa                AS glosa
        FROM Contabilidad.AsientoManualLinea l
        JOIN Contabilidad.CuentasContables c
          ON c.IdCuentaContable = l.IdCuentaContable
        JOIN Contabilidad.AsientoContable a
          ON a.IdAsientoContable = l.IdAsientoContable
        WHERE l.IdAsientoContable = :id
        ORDER BY l.Orden
    """
    filas = conn.execute(text(sql), {"id": id_asiento}).mappings().all()
    return [dict(f) for f in filas]


def plantilla_boveda(
    conn: Connection, agencia: str, tipo: str, naturaleza: str
) -> dict[str, Any] | None:
    return _one(
        conn,
        """
        SELECT p.IdCuentaDebito AS debito, p.IdCuentaCredito AS credito,
               p.IdTipoAsiento AS tipo_asiento, t.Estado AS estado_tipo
        FROM Contabilidad.PlantillaBoveda p WITH (HOLDLOCK)
        JOIN Contabilidad.TiposAsiento t WITH (HOLDLOCK) ON t.IdTipoAsiento = p.IdTipoAsiento
        WHERE p.IdAgencia = :agencia AND p.TipoMovimiento = :tipo AND p.Naturaleza = :naturaleza
          AND t.EsManual = 0
    """,
        {"agencia": agencia, "tipo": tipo, "naturaleza": naturaleza},
    )


def periodo_boveda(conn: Connection, id_fecha: int) -> dict[str, Any] | None:
    return _one(
        conn,
        """
        SELECT f.Fecha AS fecha, p.Estado AS estado
        FROM Contabilidad.FechaContable f
        LEFT JOIN Contabilidad.PeriodoContable p WITH (UPDLOCK, HOLDLOCK)
               ON p.Anio = f.Anio AND p.Mes = f.Mes
        WHERE f.IdFechaContable = :id AND f.EsDiaContable = 1
    """,
        {"id": id_fecha},
    )


def cuenta_boveda(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    return _one(
        conn,
        """
        SELECT Estado AS estado, EsImputable AS imputable
        FROM Contabilidad.CuentasContables WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCuentaContable = :id
          AND LEN(CodigoCuenta) IN (4, 6, 8, 10)
          AND NOT EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h WITH (HOLDLOCK)
                          WHERE h.IdCuentaSuperior = :id)
    """,
        {"id": id_cuenta},
    )


def crear_asiento_boveda(conn: Connection, datos: dict[str, Any]) -> int:
    numero = ejecutar_con_salidas(
        conn,
        """
        DECLARE @Numero varchar(20);
        EXEC Contabilidad.usp_GenerarNumeroAsiento @FechaAsiento = ?, @IdAgencia = ?, @NumeroAsiento = @Numero OUTPUT;
        SELECT @Numero AS numero;
    """,
        (datos["fecha"], datos["agencia"]),
    )["numero"]
    return int(
        conn.execute(
            text("""
        SET NOCOUNT ON;
        DECLARE @AsientoCreado TABLE (IdAsientoContable int NOT NULL);

        INSERT INTO Contabilidad.AsientoContable
            (NumeroAsiento, FechaAsiento, FechaSistema, IdTipoAsiento, Origen,
             Concepto, TotalDebito, TotalCredito, Estado, IdUsuarioCreacion, IdAgencia, IdFechaContable)
        OUTPUT INSERTED.IdAsientoContable INTO @AsientoCreado (IdAsientoContable)
        VALUES (:numero, :fecha, :ahora, :tipo_asiento, 'BOVEDA', :concepto,
                0, 0, 'BORRADOR', :actor, :agencia, :fecha_contable);

        SELECT IdAsientoContable FROM @AsientoCreado;
    """),
            {**datos, "numero": numero},
        ).scalar_one()
    )


def linea_boveda(
    conn: Connection,
    asiento: int,
    cuenta: int,
    agencia: str,
    monto: Decimal,
    tipo: str,
    ahora: datetime,
) -> None:
    conn.execute(
        text("""
        INSERT INTO Contabilidad.MovimientosContables
            (IdCuentaContable, IdAgencia, TipoMovimiento, Monto, FechaHora, IdAsientoContable)
        VALUES (:cuenta, :agencia, :tipo, :monto, :ahora, :asiento)
    """),
        {
            "cuenta": cuenta,
            "agencia": agencia,
            "tipo": tipo,
            "monto": monto,
            "ahora": ahora,
            "asiento": asiento,
        },
    )


def buscar_asiento_evento(conn: Connection, clave: str) -> dict[str, Any] | None:
    return _one(
        conn,
        """
        SELECT IdAsientoContable, HuellaEventoContable, Estado
        FROM Contabilidad.AsientoContable WITH (UPDLOCK, HOLDLOCK)
        WHERE ClaveEventoContable = :clave
        """,
        {"clave": clave},
    )


def obtener_plantilla(
    conn: Connection, codigo: str, fecha: date
) -> dict[str, Any] | None:
    return _one(
        conn,
        """
        SELECT TOP (1) p.IdPlantillaAsiento, p.IdConceptoContable, p.Origen, p.IdTipoAsiento,
               p.Nombre, p.Estado
        FROM Contabilidad.PlantillaAsiento p WITH (HOLDLOCK)
        JOIN Contabilidad.TiposAsiento t WITH (HOLDLOCK) ON t.IdTipoAsiento=p.IdTipoAsiento
        WHERE p.CodigoPlantilla = :codigo AND p.Estado = 1 AND t.Estado = 'A' AND t.EsManual = 0
          AND VigenciaDesde <= :fecha AND (VigenciaHasta IS NULL OR VigenciaHasta >= :fecha)
        ORDER BY VigenciaDesde DESC, Version DESC
        """,
        {"codigo": codigo, "fecha": fecha},
    )


def proxima_vigencia_plantilla(
    conn: Connection, codigo: str, fecha: date
) -> date | None:
    """Inicio de la próxima versión aprobada de la plantilla después de `fecha`."""
    fila = _one(
        conn,
        """
        SELECT MIN(p.VigenciaDesde) AS desde
        FROM Contabilidad.PlantillaAsiento p
        JOIN Contabilidad.TiposAsiento t ON t.IdTipoAsiento = p.IdTipoAsiento
        WHERE p.CodigoPlantilla = :codigo AND p.Estado = 1 AND t.Estado = 'A'
          AND t.EsManual = 0 AND p.VigenciaDesde > :fecha
        """,
        {"codigo": codigo, "fecha": fecha},
    )
    return fila["desde"] if fila else None


def obtener_lineas_plantilla(
    conn: Connection,
    id_plantilla: int,
    *,
    para_detalle: bool = False,
    para_imputacion: bool = False,
) -> list[dict[str, Any]]:
    filas = conn.execute(
        text(
            """
            SELECT d.IdCuentaContable, d.TipoMovimiento, d.ComponenteImporte, d.OrigenCuenta, d.CodigoRol,
                   c.Estado, c.EsImputable, c.CodigoCuenta, c.NombreCuenta, d.Orden,
                   CASE WHEN EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h
                                     WHERE h.IdCuentaSuperior = c.IdCuentaContable)
                        THEN 1 ELSE 0 END AS TieneHijas
            FROM Contabilidad.PlantillaAsientoDetalle AS d WITH (HOLDLOCK)
            LEFT JOIN Contabilidad.CuentasContables AS c
                ON c.IdCuentaContable = d.IdCuentaContable
            WHERE d.IdPlantillaAsiento = :id
            ORDER BY d.Orden
            """
        ),
        {"id": id_plantilla},
    ).mappings()
    if not para_detalle and not para_imputacion:
        # La huella de E0-08 conserva los campos originales.
        filas = filas.columns(
            "IdCuentaContable",
            "TipoMovimiento",
            "ComponenteImporte",
            "OrigenCuenta",
            "CodigoRol",
            "Estado",
            "EsImputable",
            "CodigoCuenta",
        )
    return [dict(fila) for fila in filas]


def periodo_abierto(conn: Connection, fecha: date) -> bool:
    fila = _one(
        conn,
        """
        SELECT Estado
        FROM Contabilidad.PeriodoContable WITH (HOLDLOCK)
        WHERE Anio = :anio AND Mes = :mes
        """,
        {"anio": fecha.year, "mes": fecha.month},
    )
    return fila is not None and fila["Estado"] == "ABIERTO"


# E4-06 (#384) · Estado del día contable
# Una fila en Contabilidad.CierreDiario: EN_CIERRE (el cierre empezó) o CERRADO. Sin
# fila, el día está abierto. El trigger trg_AsientoContable_DiaCerrado (THROW 56110)
# protege la base; esta lectura adelanta el 409 dentro del applock de contabilización.


def dia_cerrado(conn: Connection, id_fecha_contable: int) -> bool:
    """¿El día contable está CERRADO o EN_CIERRE?

    Si ya se tomó el applock exclusivo de contabilización, el cierre también debe
    esperar ese bloqueo de la entidad. Basta leer la clave exacta sin bloquear el
    hueco entre cooperativas. Las consultas sin ese applock conservan HOLDLOCK.
    Mientras la migración 202611302100 no esté aplicada, no hay días cerrados.
    """
    fila = _one(
        conn,
        """
        DECLARE @entidad smallint = ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1);
        -- Debe coincidir con el recurso que toma bloquear_contabilizacion.
        DECLARE @recurso nvarchar(255) = CONCAT(N'Contabilidad.ContabilizarAsiento',
            CASE WHEN @entidad <> 1 THEN CONCAT(N':', @entidad) END);
        IF OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NULL
            SELECT CAST(0 AS bit) AS cerrado;
        ELSE IF COL_LENGTH(N'Contabilidad.CierreDiario', N'IdEntidad') IS NOT NULL
            AND APPLOCK_MODE(N'public', @recurso, N'Transaction') = N'Exclusive'
            EXEC sys.sp_executesql N'
                SELECT CAST(CASE WHEN EXISTS (
                    SELECT 1 FROM Contabilidad.CierreDiario WITH (READCOMMITTEDLOCK, FORCESEEK)
                    WHERE IdFechaContable = @id AND IdEntidad = @entidad
                ) THEN 1 ELSE 0 END AS bit) AS cerrado;',
                N'@id int, @entidad smallint', :id, @entidad;
        ELSE
            SELECT CAST(CASE WHEN EXISTS (
                SELECT 1 FROM Contabilidad.CierreDiario WITH (HOLDLOCK)
                WHERE IdFechaContable = :id
            ) THEN 1 ELSE 0 END AS bit) AS cerrado;
        """,
        {"id": id_fecha_contable},
    )
    return bool(fila and fila["cerrado"])


@dataclass(frozen=True)
class FechaModificable:
    """Resultado de Contabilidad.fn_FechaModificable.

    `motivo` es None si se puede cambiar; si no: FECHA_NO_ENCONTRADA, FECHA_EN_CURSO,
    DIA_CERRADO, PERIODO_CERRADO o FECHA_CON_MOVIMIENTOS (en ese orden de prioridad).
    """

    modificable: bool
    motivo: str | None


def fecha_modificable(conn: Connection, fecha: date) -> FechaModificable:
    """¿Se puede cambiar este día del calendario contable (por ejemplo, un feriado)?

    El servicio de feriados debe llamarla dentro de su transacción y con el applock de
    contabilización tomado (bloquear_contabilizacion), y escribir el cambio en esa
    misma transacción: así ninguna operación toma ese día entre la consulta y el
    cambio.
    """
    fila = _one(
        conn,
        """
        SELECT Modificable AS modificable, Motivo AS motivo
        FROM Contabilidad.fn_FechaModificable(:fecha)
        """,
        {"fecha": fecha},
    )
    if fila is None:  # la función siempre devuelve una fila
        raise RuntimeError("fn_FechaModificable no devolvió resultado.")
    return FechaModificable(bool(fila["modificable"]), fila["motivo"])


def insertar_asiento_automatico(conn: Connection, datos: dict[str, Any]) -> int:
    valor = conn.execute(
        text(
            """
            SET NOCOUNT ON;
            DECLARE @numero varchar(20);
            DECLARE @asiento TABLE (IdAsientoContable int NOT NULL);

            EXEC Contabilidad.usp_GenerarNumeroAsiento
                @FechaAsiento = :fecha, @IdAgencia = :agencia,
                @NumeroAsiento = @numero OUTPUT;

            INSERT INTO Contabilidad.AsientoContable (
                NumeroAsiento, FechaAsiento, FechaSistema, IdTipoAsiento, Origen,
                Concepto, TotalDebito, TotalCredito, Estado, IdUsuarioCreacion,
                IdAgencia, IdConceptoContable, IdFechaContable, IdPlantillaAsiento,
                ClaveEventoContable, HuellaEventoContable, IdTransaccion, IdAsientoReversion
            )
            OUTPUT inserted.IdAsientoContable INTO @asiento
            VALUES (
                @numero, :fecha, :fecha_hora, :tipo, :origen, :nombre, 0, 0,
                'BORRADOR', :usuario, :agencia, :concepto, :id_fecha,
                :plantilla, :evento, :huella, :transaccion, :original
            );

            SELECT IdAsientoContable FROM @asiento;
            """
        ),
        datos,
    ).scalar_one()
    return int(valor)


def insertar_lineas_asiento(conn: Connection, lineas: list[dict[str, Any]]) -> None:
    conn.execute(
        text(
            """
            INSERT INTO Contabilidad.MovimientosContables (
                IdCuentaContable, IdTransaccion, IdAgencia, TipoMovimiento,
                Monto, FechaHora, IdAsientoContable
            )
            VALUES (:cuenta, :transaccion, :agencia, :lado, :monto, :fecha_hora, :asiento)
            """
        ),
        lineas,
    )


def insertar_lineas_manuales(conn: Connection, lineas: list[dict[str, Any]]) -> None:
    """Como insertar_lineas_asiento, con la glosa de cada línea (#456)."""
    conn.execute(
        text(
            """
            INSERT INTO Contabilidad.MovimientosContables (
                IdCuentaContable, IdTransaccion, IdAgencia, TipoMovimiento,
                Monto, FechaHora, IdAsientoContable, Glosa
            )
            VALUES (:cuenta, :transaccion, :agencia, :lado, :monto, :fecha_hora,
                    :asiento, :glosa)
            """
        ),
        lineas,
    )


# PAR-I03 (#868) · Bloqueo del día contable
# Cada operación toma el suyo en modo compartido y el cierre diario, en exclusivo. Va
# por día y entidad: cerrar D no detiene a quien ya registra en D+1. Solo el cierre
# espera por el día, y lo hace antes de pedir ningún otro bloqueo. Las dos consultas
# arman la misma clave: `Contabilidad.DiaContable:<entidad>:<día>`.
_BLOQUEAR_DIA = """
    DECLARE @clave nvarchar(255) = CONCAT(N'Contabilidad.DiaContable:',
        ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1), N':',
        CAST(:id AS int));
    DECLARE @bloqueo int;
    EXEC @bloqueo = sys.sp_getapplock
        @Resource = @clave,
        @LockMode = 'Exclusive',
        @LockOwner = 'Transaction',
        @LockTimeout = 10000;
    IF @bloqueo < 0
        THROW 56106, N'No se pudo obtener el bloqueo del día contable.', 1;
"""


def fijar_dia_contable(conn: Connection, fecha_hora: datetime) -> int | None:
    """Primer día contable abierto para `fecha_hora`, retenido hasta el fin de la
    transacción; None si el calendario no cubre la fecha.

    Lee el día y lo bloquea en un solo viaje. Si ese día se está cerrando o ya se
    cerró, sigue con el próximo día contable. No espera nunca (`@LockTimeout = 0`): así
    no puede formar un interbloqueo con el cierre. Mientras la migración 202611302100
    no esté aplicada, no hay días cerrados.
    """
    fila = _one(
        conn,
        """
        DECLARE @id int = Contabilidad.fn_IdFechaContable(
            CAST(:fecha_hora AS datetime2));
        DECLARE @clave nvarchar(255), @bloqueo int, @cerrado int;
        DECLARE @entidad smallint = ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1);
        WHILE @id IS NOT NULL
        BEGIN
            SET @clave = CONCAT(N'Contabilidad.DiaContable:',
                ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1), N':', @id);
            EXEC @bloqueo = sys.sp_getapplock
                @Resource = @clave,
                @LockMode = 'Shared',
                @LockOwner = 'Transaction',
                @LockTimeout = 0;
            IF @bloqueo < -1
                THROW 56106, N'No se pudo obtener el bloqueo del día contable.', 1;
            IF @bloqueo >= 0
            BEGIN
                SET @cerrado = 0;
                IF COL_LENGTH(N'Contabilidad.CierreDiario', N'IdEntidad') IS NOT NULL
                    EXEC sys.sp_executesql N'
                        SELECT @cerrado = COUNT(*) FROM Contabilidad.CierreDiario
                            WITH (READCOMMITTEDLOCK, FORCESEEK)
                        WHERE IdFechaContable = @id AND IdEntidad = @entidad;',
                        N'@id int, @entidad smallint, @cerrado int OUTPUT',
                        @id, @entidad, @cerrado OUTPUT;
                ELSE IF OBJECT_ID(N'Contabilidad.CierreDiario', N'U') IS NOT NULL
                    SET @cerrado = (
                        SELECT COUNT(*) FROM Contabilidad.CierreDiario
                        WHERE IdFechaContable = @id
                    );
                IF @cerrado = 0 BREAK;
            END;
            SET @id = (
                SELECT TOP (1) s.IdFechaContable
                FROM Contabilidad.FechaContable AS s
                WHERE s.EsDiaContable = 1
                  AND s.Fecha > (
                      SELECT d.Fecha FROM Contabilidad.FechaContable AS d
                      WHERE d.IdFechaContable = @id
                  )
                ORDER BY s.Fecha
            );
        END;
        SELECT @id AS id_fecha_contable;
        """,
        {"fecha_hora": fecha_hora},
    )
    return fila["id_fecha_contable"] if fila else None


def bloquear_dia_contable(conn: Connection, id_fecha_contable: int) -> None:
    """Reserva el día para cerrarlo: espera a las operaciones que ya lo fijaron y, hasta
    el fin de la transacción, las nuevas pasan al siguiente. Va antes de
    `bloquear_contabilizacion`; al revés, esperaría a quien necesita ese bloqueo.
    """
    conn.execute(text(_BLOQUEAR_DIA), {"id": id_fecha_contable})


def bloquear_contabilizacion(conn: Connection) -> None:
    # Bóveda y el motor automático deben entrar antes de bloquear numeración,
    # asientos o cuentas. La transacción conserva el bloqueo entre ambos tramos.
    conn.execute(
        text(f"""
        {declarar_recurso("N'Contabilidad.ContabilizarAsiento'")}
        DECLARE @Resultado int;
        EXEC @Resultado = sys.sp_getapplock
            @Resource = @recurso,
            @LockMode = 'Exclusive',
            @LockOwner = 'Transaction',
            @LockTimeout = 10000;
        IF @Resultado < 0
            THROW 56106, N'No se pudo obtener el bloqueo de contabilización.', 1;
    """)
    )


def contabilizar_asiento(conn: Connection, id_asiento: int) -> None:
    conn.execute(
        text("EXEC Contabilidad.usp_ContabilizarAsiento @IdAsientoContable = :id"),
        {"id": id_asiento},
    )
    conn.execute(
        text("EXEC Contabilidad.usp_E401_AplicarSaldos @IdAsiento = :id"),
        {"id": id_asiento},
    )


# E4-04 (#383) · Asientos manuales: borrador
# La cabecera vive en AsientoContable desde el borrador (BORRADOR, totales 0/0 y número
# provisional 'B' + Contabilidad.SeqBorradorAsiento); sus líneas, en AsientoManualLinea
# hasta que se aprueba. Origen 'MANUAL' y tipo ASIENTO_MANUAL o, para los saldos
# iniciales (E4-08, #386), MANUAL_APERTURA (los dos con EsManual = 1).

TIPO_ASIENTO_MANUAL = "ASIENTO_MANUAL"
TIPO_ASIENTO_APERTURA = "MANUAL_APERTURA"


def id_tipo_asiento_manual(
    conn: Connection, codigo: str = TIPO_ASIENTO_MANUAL
) -> int | None:
    """IdTipoAsiento del tipo manual activo, o None si falta o está desactivado."""
    fila = _one(
        conn,
        """
        SELECT IdTipoAsiento
        FROM Contabilidad.TiposAsiento
        WHERE Codigo = :codigo AND EsManual = 1 AND Estado = 'A'
        """,
        {"codigo": codigo},
    )
    return int(fila["IdTipoAsiento"]) if fila else None


def estado_apertura(conn: Connection, parametro: str) -> tuple[bool, bool]:
    """E4-08 (#386): (hay un asiento de apertura contabilizado, hay una confirmación
    vigente de inicio desde cero). Uno REVERSADO ya no cuenta."""
    fila = conn.execute(
        text(
            """
            SELECT
                CASE WHEN EXISTS (
                    SELECT 1 FROM Contabilidad.AsientoContable AS a
                    JOIN Contabilidad.TiposAsiento AS t
                      ON t.IdTipoAsiento = a.IdTipoAsiento
                    WHERE t.Codigo = :tipo AND a.Estado = 'CONTABILIZADO'
                      AND a.IdAsientoReversion IS NULL
                ) THEN 1 ELSE 0 END,
                CASE WHEN EXISTS (
                    SELECT 1 FROM Parametros.ParametroValor AS v
                    JOIN Parametros.Parametro AS p ON p.IdParametro = v.IdParametro
                    CROSS JOIN (SELECT CAST(SYSDATETIMEOFFSET()
                        AT TIME ZONE 'SA Pacific Standard Time' AS date) AS Fecha) AS h
                    WHERE p.Clave = :parametro AND v.Estado = 'A' AND v.Valor = 'true'
                      AND v.VigenciaDesde <= h.Fecha
                      AND (v.VigenciaHasta IS NULL OR v.VigenciaHasta >= h.Fecha)
                ) THEN 1 ELSE 0 END
            """
        ),
        {"tipo": TIPO_ASIENTO_APERTURA, "parametro": parametro},
    ).one()
    return bool(fila[0]), bool(fila[1])


def agencia_activa(conn: Connection, id_agencia: str) -> bool:
    fila = _one(
        conn,
        "SELECT 1 AS activa FROM Organizacion.Agencia WHERE IdAgencia = :id AND Estado = 'A'",
        {"id": id_agencia},
    )
    return fila is not None


def cuentas_asiento_manual(
    conn: Connection, ids: list[int]
) -> dict[int, dict[str, Any]]:
    """Cuentas de las líneas, por id, con lo que exige una línea manual: activa,
    imputable, sin hijas, de un nivel imputable y que no sea solo automática."""
    if not ids:
        return {}
    filas = (
        conn.execute(
            text(
                """
            SELECT c.IdCuentaContable, c.Estado, c.EsImputable, c.CodigoCuenta,
                   c.SoloAutomatica,
                   CASE WHEN EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h
                                     WHERE h.IdCuentaSuperior = c.IdCuentaContable)
                        THEN 1 ELSE 0 END AS TieneHijas
            FROM Contabilidad.CuentasContables c WITH (HOLDLOCK)
            WHERE c.IdCuentaContable IN :ids
            """
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": ids},
        )
        .mappings()
        .all()
    )
    return {int(f["IdCuentaContable"]): dict(f) for f in filas}


def insertar_borrador_manual(conn: Connection, datos: dict[str, Any]) -> int:
    """Cabecera del borrador: BORRADOR, totales 0/0 y número provisional 'B' + n."""
    valor = conn.execute(
        text(
            """
            SET NOCOUNT ON;
            DECLARE @n bigint = NEXT VALUE FOR Contabilidad.SeqBorradorAsiento;
            DECLARE @asiento TABLE (IdAsientoContable int NOT NULL);

            INSERT INTO Contabilidad.AsientoContable (
                NumeroAsiento, FechaAsiento, FechaSistema, IdTipoAsiento, Origen,
                Concepto, TotalDebito, TotalCredito, Estado, IdUsuarioCreacion,
                IdAgencia, IdFechaContable
            )
            OUTPUT inserted.IdAsientoContable INTO @asiento
            VALUES (
                CONCAT('B', @n), :fecha, :fecha_hora, :tipo, 'MANUAL',
                :concepto, 0, 0, 'BORRADOR', :usuario,
                :agencia, :id_fecha
            );

            SELECT IdAsientoContable FROM @asiento;
            """
        ),
        datos,
    ).scalar_one()
    return int(valor)


def bloquear_asiento(conn: Connection, id_asiento: int) -> dict[str, Any] | None:
    """Cabecera bloqueada (UPDLOCK) para editar, anular, enviar o reversar."""
    return _one(
        conn,
        """
        SELECT IdAsientoContable AS id_asiento_contable,
               NumeroAsiento     AS numero_asiento,
               Estado            AS estado,
               Origen            AS origen,
               Concepto          AS concepto,
               IdAgencia         AS id_agencia,
               FechaAsiento      AS fecha_asiento,
               IdFechaContable   AS id_fecha_contable,
               IdAsientoReversion AS id_asiento_reversion
        FROM Contabilidad.AsientoContable WITH (UPDLOCK, HOLDLOCK)
        WHERE IdAsientoContable = :id
        """,
        {"id": id_asiento},
    )


def marcar_pendiente_manual(conn: Connection, id_asiento: int) -> None:
    """BORRADOR -> PENDIENTE_APROBACION al enviarlo a E0-08."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.AsientoContable SET Estado = 'PENDIENTE_APROBACION'
            WHERE IdAsientoContable = :id AND Estado = 'BORRADOR' AND Origen = 'MANUAL'
            """
        ),
        {"id": id_asiento},
    )
    if resultado.rowcount != 1:
        raise RuntimeError("El borrador cambió de estado durante el envío.")


def generar_numero_asiento(conn: Connection, fecha: date, agencia: str) -> str:
    """Número real YYYYMMDD-AAA-000001 (usp_GenerarNumeroAsiento, dentro de la
    transacción que lo asigna)."""
    return str(
        ejecutar_con_salidas(
            conn,
            """
        DECLARE @Numero varchar(20);
        EXEC Contabilidad.usp_GenerarNumeroAsiento @FechaAsiento = ?, @IdAgencia = ?, @NumeroAsiento = @Numero OUTPUT;
        SELECT @Numero AS numero;
    """,
            (fecha, agencia),
        )["numero"]
    )


def asignar_numero_asiento_manual(
    conn: Connection, id_asiento: int, numero: str
) -> None:
    """Reemplaza el número provisional por el real. Solo el número: la fecha del
    asiento (FechaAsiento, IdFechaContable) es la que vio el aprobador."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.AsientoContable SET NumeroAsiento = :numero
            WHERE IdAsientoContable = :id AND Estado = 'PENDIENTE_APROBACION'
              AND Origen = 'MANUAL'
            """
        ),
        {"id": id_asiento, "numero": numero},
    )
    if resultado.rowcount != 1:
        raise RuntimeError("El asiento cambió de estado durante la aprobación.")


def volver_a_borrador_manual(conn: Connection, id_asiento: int) -> int:
    """PENDIENTE_APROBACION -> BORRADOR (rechazo, cancelación o solicitud que ya no
    está en curso). Idempotente: devuelve las filas cambiadas (0 o 1)."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.AsientoContable SET Estado = 'BORRADOR'
            WHERE IdAsientoContable = :id AND Estado = 'PENDIENTE_APROBACION'
              AND Origen = 'MANUAL'
            """
        ),
        {"id": id_asiento},
    )
    return int(resultado.rowcount)


def actualizar_borrador_manual(
    conn: Connection, id_asiento: int, concepto: str, agencia: str, tipo: int
) -> None:
    """Concepto, agencia y tipo del borrador; la fecha contable no cambia."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.AsientoContable
            SET Concepto = :concepto, IdAgencia = :agencia, IdTipoAsiento = :tipo
            WHERE IdAsientoContable = :id AND Estado = 'BORRADOR' AND Origen = 'MANUAL'
            """
        ),
        {"id": id_asiento, "concepto": concepto, "agencia": agencia, "tipo": tipo},
    )
    if resultado.rowcount != 1:
        raise RuntimeError("El borrador cambió de estado durante la edición.")


def reemplazar_lineas_manuales(
    conn: Connection, id_asiento: int, lineas: list[dict[str, Any]]
) -> None:
    """Reemplaza todas las líneas del borrador (`orden`, `cuenta`, `lado`, `monto`,
    `glosa`)."""
    conn.execute(
        text(
            "DELETE FROM Contabilidad.AsientoManualLinea WHERE IdAsientoContable = :id"
        ),
        {"id": id_asiento},
    )
    if not lineas:
        return
    conn.execute(
        text(
            """
            INSERT INTO Contabilidad.AsientoManualLinea (
                IdAsientoContable, Orden, IdCuentaContable, TipoMovimiento, Monto, Glosa
            )
            VALUES (:asiento, :orden, :cuenta, :lado, :monto, :glosa)
            """
        ),
        [{**linea, "asiento": id_asiento} for linea in lineas],
    )


def anular_borrador_manual(
    conn: Connection, id_asiento: int, motivo: str, actor: int
) -> None:
    """ANULADO con su número provisional; el motivo queda en AsientoManualAnulacion."""
    resultado = conn.execute(
        text(
            """
            UPDATE Contabilidad.AsientoContable SET Estado = 'ANULADO'
            WHERE IdAsientoContable = :id AND Estado = 'BORRADOR' AND Origen = 'MANUAL'
            """
        ),
        {"id": id_asiento},
    )
    if resultado.rowcount != 1:
        raise RuntimeError("El borrador cambió de estado durante la anulación.")
    conn.execute(
        text(
            """
            INSERT INTO Contabilidad.AsientoManualAnulacion
                (IdAsientoContable, Motivo, AnuladoPor)
            VALUES (:id, :motivo, :actor)
            """
        ),
        {"id": id_asiento, "motivo": motivo, "actor": actor},
    )


def cuenta_para_plantilla(conn: Connection, id_cuenta: int) -> dict[str, Any] | None:
    return _one(
        conn,
        """
        SELECT c.Estado, c.EsImputable, c.CodigoCuenta,
               CASE WHEN EXISTS (SELECT 1 FROM Contabilidad.CuentasContables h
                                 WHERE h.IdCuentaSuperior = c.IdCuentaContable)
                    THEN 1 ELSE 0 END AS TieneHijas
        FROM Contabilidad.CuentasContables c WITH (HOLDLOCK)
        WHERE c.IdCuentaContable=:id
        """,
        {"id": id_cuenta},
    )
