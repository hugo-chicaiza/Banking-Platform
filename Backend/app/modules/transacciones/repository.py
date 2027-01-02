"""SQL de Transacciones. Solo consultas parametrizadas con fragmentos fijos."""

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, text

from app.core.database.procedimientos import ejecutar_con_salidas
from app.modules.contabilidad.service import ahora_ecuador
from app.modules.notificaciones import eventos

Fila = dict[str, Any]

_COLUMNAS = """
t.IdTransaccion, t.NumeroComprobante, t.RegistroUnico, t.MTI, t.STAN, t.RRN,
t.TipoOperacion, t.TipoTransaccion, t.IdCuenta, t.IdCuentaDestino, t.IdTarjeta,
t.IdCanal, t.IdATM AS IdTerminal, t.IdAgencia, t.IdJornadaCaja,
t.IdTransaccionRelacionada, t.Monto, t.CodigoRespuesta, t.Estado,
t.IdFechaContable, t.FechaHoraSistema, t.CreadoPor, t.NumeroAutorizacion,
COALESCE(t.IdAgencia, c.IdAgencia) AS AgenciaOperacion
"""
_ORIGEN = """
FROM Transacciones.Transaccion t
JOIN Cuentas.Cuenta c ON c.IdCuenta = t.IdCuenta
"""
# PAR-I04: nombre del tipo propio con el que se registró, si fue con uno.
_TIPO_PROPIO = """
LEFT JOIN Transacciones.TransaccionTipoEntidad tp
  ON tp.IdEntidad = t.IdEntidad AND tp.IdTransaccion = t.IdTransaccion
"""

# --- TRX-01 consulta -----------------------------------------------------------------

_FILTROS = {
    "id_cuenta": " AND t.IdCuenta = :id_cuenta",
    "tipo_transaccion": " AND t.TipoTransaccion = :tipo_transaccion",
    "estado": " AND t.Estado = :estado",
    "id_canal": " AND t.IdCanal = :id_canal",
    "id_cajero": " AND t.CreadoPor = :id_cajero",
    "id_jornada": " AND t.IdJornadaCaja = :id_jornada",
    "numero_comprobante": (
        " AND t.NumeroComprobante = CAST(:numero_comprobante AS varchar(30))"
    ),
    "desde": " AND t.FechaHoraSistema >= :desde",
    "hasta": " AND t.FechaHoraSistema < :hasta",
    # Agencia efectiva de la transacción o, si falta, de la cuenta.
    "alcance": " AND t.AgenciaOperacion = :alcance",
}
ORDEN = {
    "fechaHoraSistema": "t.FechaHoraSistema",
    "monto": "t.Monto",
    "idTransaccion": "t.IdTransaccion",
}


_RECHAZOS_SIN_CUENTA = """
SELECT NULL,NULL,NULL,NULL,NULL,NULL,'Normal',r.TipoTransaccion,r.CuentaSolicitada,
       NULL,NULL,canal.IdCanal,NULL,r.IdAgencia,r.IdJornada,NULL,r.Monto,
       r.CodigoRespuesta,'Rechazada',NULL,r.FechaHora,r.IdCajero,NULL,r.IdAgencia,r.IdRechazo,NULL
FROM Transacciones.RechazoVentanillaSinCuenta r
LEFT JOIN Canal.Canal canal ON canal.CodigoCanal='VENT'
"""


def listar_transacciones(
    conn: Connection,
    filtros: dict[str, Any],
    orden: tuple[str, str],
    offset: int,
    limite: int,
) -> tuple[list[Fila], int]:
    parametros = {k: v for k, v in filtros.items() if v is not None}
    where = " WHERE 1 = 1" + "".join(_FILTROS[k] for k in parametros)
    columna = ORDEN[orden[0]]
    direccion = "DESC" if orden[1] == "desc" else "ASC"
    orden_sql = f"{columna} {direccion}"
    if orden[0] != "idTransaccion":
        orden_sql += f", t.IdTransaccion {direccion}"
    origen = (
        " FROM (SELECT"
        + _COLUMNAS
        + ", CAST(NULL AS bigint) AS IdRechazoSinCuenta, tp.Nombre AS NombreTipoPropio"
        + _ORIGEN
        + _TIPO_PROPIO
        + " UNION ALL "
        + _RECHAZOS_SIN_CUENTA
        + ") t"
    )
    total = conn.execute(
        text("SELECT COUNT_BIG(*)" + origen + where),
        parametros,
    ).scalar_one()
    filas = conn.execute(
        text(
            "SELECT t.*"
            + origen
            + where
            + f" ORDER BY {orden_sql}, t.IdRechazoSinCuenta {direccion}"
            + " OFFSET :offset ROWS FETCH NEXT :limite ROWS ONLY"
        ),
        {**parametros, "offset": offset, "limite": limite},
    ).mappings()
    return [dict(fila) for fila in filas], int(total)


# --- TRX-02: detalle de transacción ----------


def obtener_transaccion(
    conn: Connection,
    id_transaccion: int,
    bloquear: bool = False,
) -> Fila | None:
    origen = (
        """
        FROM Transacciones.Transaccion t WITH (UPDLOCK, HOLDLOCK)
        JOIN Cuentas.Cuenta c ON c.IdCuenta = t.IdCuenta
        """
        if bloquear
        else """
        FROM Transacciones.Transaccion t
        JOIN Cuentas.Cuenta c ON c.IdCuenta = t.IdCuenta
        """
    )

    consulta = (
        "SELECT"
        + _COLUMNAS
        + ", tp.Nombre AS NombreTipoPropio"
        + origen
        + _TIPO_PROPIO
        + " WHERE t.IdTransaccion = :id"
    )

    fila = (
        conn.execute(
            text(consulta),
            {"id": id_transaccion},
        )
        .mappings()
        .first()
    )

    return dict(fila) if fila is not None else None


# --- CAJ-09/11 y TRX-03: escritura -----------------------------


def buscar_por_registro_unico(conn: Connection, registro_unico: str) -> Fila | None:
    """Transacción con ese RegistroUnico del sistema, bloqueada."""
    sql = """
        SELECT t.IdTransaccion, t.NumeroComprobante, t.TipoTransaccion, t.Estado,
               t.CodigoRespuesta, t.Monto, t.IdCuenta, t.IdAgencia, t.IdJornadaCaja,
               t.CreadoPor, t.FechaHoraSistema, t.NumeroAutorizacion, t.IdCanal
        FROM Transacciones.Transaccion AS t WITH (UPDLOCK, HOLDLOCK)
        WHERE t.RegistroUnico = :registro_unico
    """
    if registro_unico.isascii() and len(registro_unico) <= 12:
        sql = sql.replace(":registro_unico", "CONVERT(varchar(12), :registro_unico)")
    fila = (
        conn.execute(text(sql), {"registro_unico": registro_unico}).mappings().first()
    )
    return dict(fila) if fila is not None else None


def buscar_por_clave(conn: Connection, id_canal: int, clave: str) -> Fila | None:
    """Operación previa con esa clave de idempotencia en el canal, bloqueada.

    Las filas anteriores a la columna guardaban la clave del cliente en RegistroUnico.
    El bloqueo de rango (HOLDLOCK) serializa dos reintentos simultáneos de la misma clave.
    """
    sql = """
        SELECT t.IdTransaccion, t.NumeroComprobante, t.TipoTransaccion, t.Estado,
               t.CodigoRespuesta, t.Monto, t.IdCuenta, t.IdAgencia, t.IdJornadaCaja,
               t.CreadoPor, t.FechaHoraSistema, t.NumeroAutorizacion, t.IdCanal
        FROM Transacciones.Transaccion AS t WITH (UPDLOCK, HOLDLOCK)
        WHERE t.IdCanal = :canal
          AND (t.ClaveIdempotencia = :clave
               OR (t.ClaveIdempotencia IS NULL AND t.RegistroUnico = :clave))
    """
    # pyodbc puede enviar un str como NVARCHAR aun con setinputsizes(VARCHAR).
    # Convertir el parámetro ASCII evita convertir las dos columnas indexadas.
    if clave.isascii() and len(clave) <= 64:
        sql = sql.replace(":clave", "CONVERT(varchar(64), :clave)")
    fila = (
        conn.execute(text(sql), {"canal": id_canal, "clave": clave}).mappings().first()
    )
    return dict(fila) if fila is not None else None


def vincular_clave(conn: Connection, id_transaccion: int, clave: str) -> None:
    conn.execute(
        text("""
            UPDATE Transacciones.Transaccion
            SET ClaveIdempotencia = :clave
            WHERE IdTransaccion = :id
        """),
        {"id": id_transaccion, "clave": clave},
    )


def obtener_cuenta(
    conn: Connection,
    id_cuenta: int,
) -> Fila | None:
    """Obtiene y bloquea la cuenta durante la operación."""

    fila = (
        conn.execute(
            text(
                """
                SELECT
                    IdCuenta,
                    IdAgencia,
                    Saldo,
                    SaldoRetenido,
                    Estado
                FROM Cuentas.Cuenta WITH (UPDLOCK, HOLDLOCK)
                WHERE IdCuenta = :id
                """
            ),
            {"id": id_cuenta},
        )
        .mappings()
        .first()
    )

    return dict(fila) if fila is not None else None


def restricciones_cuenta(
    conn: Connection,
    id_cuenta: int,
) -> Fila | None:
    """Estado del titular y permiso presencial del producto de la cuenta.

    Solo lectura de Clientes y ProductosFinancieros (FK de Cuentas.Cuenta).
    """
    fila = (
        conn.execute(
            text(
                """
                SELECT
                    c.Estado AS EstadoCuenta,
                    cl.IdCliente,
                    cl.Estado AS EstadoCliente,
                    cl.TipoCliente,
                    cl.FechaNacimiento,
                    p.PermiteOperacionesPresenciales,
                    tp.Codigo AS CodigoTipoProducto
                FROM Cuentas.Cuenta AS c WITH (UPDLOCK, HOLDLOCK)
                LEFT JOIN Clientes.Cliente AS cl WITH (HOLDLOCK)
                    ON cl.IdCliente = c.IdCliente
                LEFT JOIN ProductosFinancieros.Producto AS p
                    ON p.IdProducto = c.IdProducto
                LEFT JOIN ProductosFinancieros.TipoProducto AS tp
                    ON tp.IdTipoProducto = p.IdTipoProducto
                WHERE c.IdCuenta = :id
                """
            ),
            {"id": id_cuenta},
        )
        .mappings()
        .first()
    )

    return dict(fila) if fila is not None else None


def saldo_disponible(
    conn: Connection,
    id_cuenta: int,
) -> Any:
    """Calcula el saldo disponible de la cuenta."""

    return conn.execute(
        text(
            """
            SELECT Saldo - SaldoRetenido
            FROM Cuentas.Cuenta
            WHERE IdCuenta = :id
            """
        ),
        {"id": id_cuenta},
    ).scalar_one()


def monto_diario_operaciones(
    conn: Connection, id_cuenta: int, id_canal: int, tipo: str, fecha: date
) -> Decimal:
    return conn.execute(
        text("""
            SELECT COALESCE(SUM(Monto), 0)
            FROM Transacciones.Transaccion
            WHERE IdCuenta=:cuenta AND IdCanal=:canal AND TipoTransaccion=:tipo
              AND Estado='Completada' AND TipoOperacion='Normal'
              AND FechaHoraSistema>=:desde AND FechaHoraSistema<:hasta
        """),
        {
            "cuenta": id_cuenta,
            "canal": id_canal,
            "tipo": tipo,
            "desde": fecha,
            "hasta": fecha + timedelta(days=1),
        },
    ).scalar_one()


def codigo_canal(conn: Connection, id_canal: int) -> str | None:
    valor = conn.execute(
        text(
            "SELECT CodigoCanal FROM Canal.Canal WHERE IdCanal = :id AND Estado = 'A'"
        ),
        {"id": id_canal},
    ).scalar_one_or_none()
    return None if valor is None else str(valor).strip()


def operacion_permitida_en_canal(conn: Connection, tipo: str, id_canal: int) -> bool:
    return (
        conn.execute(
            text("""
            SELECT 1 FROM Transacciones.TipoTransaccionCanal c WITH (HOLDLOCK)
            JOIN Canal.Canal canal WITH (HOLDLOCK) ON canal.IdCanal=c.IdCanal
            WHERE c.CodigoTipo=:tipo AND c.IdCanal=:canal
              AND c.Permitido=1 AND canal.Estado='A'
        """),
            {"tipo": tipo, "canal": id_canal},
        ).scalar_one_or_none()
        is not None
    )


def canal_fuera_de_horario(conn: Connection, id_canal: int, ahora: datetime) -> bool:
    """Un día sin configuración conserva la disponibilidad anterior del canal."""
    return (
        conn.execute(
            text("""
                SELECT 1 FROM Canal.HorarioAtencion WITH (HOLDLOCK)
                WHERE IdEntidad=CONVERT(smallint,SESSION_CONTEXT(N'IdEntidad'))
                  AND IdCanal=:canal AND DiaISO=:dia
                  AND (AbreMinuto IS NULL OR :minuto<AbreMinuto OR :minuto>=CierraMinuto)
            """),
            {
                "canal": id_canal,
                "dia": ahora.isoweekday(),
                "minuto": ahora.hour * 60 + ahora.minute,
            },
        ).scalar_one_or_none()
        == 1
    )


def vincular_solicitud(
    conn: Connection, id_transaccion: int, id_solicitud: int
) -> None:
    """Enlaza la ejecución con su solicitud E0-08 (índice único: una sola ejecución)."""
    conn.execute(
        text("""
            UPDATE Transacciones.Transaccion SET IdSolicitud=:solicitud
            WHERE IdTransaccion=:transaccion
        """),
        {"solicitud": id_solicitud, "transaccion": id_transaccion},
    )


def registrar_motivo_reverso(
    conn: Connection, id_transaccion: int, motivo: str
) -> None:
    conn.execute(
        text("""
            UPDATE Transacciones.Transaccion SET MotivoReverso=:motivo
            WHERE IdTransaccion=:transaccion AND TipoOperacion='Reverso'
        """),
        {"motivo": motivo, "transaccion": id_transaccion},
    )


def registrar_fecha_valor(
    conn: Connection, transacciones: list[int], fecha: date
) -> None:
    """PAR-I05: el reverso cuenta desde ese día para el interés de la cuenta."""
    conn.execute(
        text("""
            INSERT Transacciones.ReversoFechaValor (IdTransaccion,FechaValor)
            VALUES (:transaccion,:fecha)
        """),
        [{"transaccion": t, "fecha": fecha} for t in transacciones],
    )


@dataclass(frozen=True)
class CapasAutorizacion:
    """Parámetros E7-01 del autorizador (202612021400). Sin ellos, la llamada es la anterior."""

    id_fecha_contable: int
    aplicar_limite_institucional: bool
    grupos_limite: tuple[int, ...] = ()
    id_agencia_limite: str | None = None
    id_cliente_presentante: int | None = None


def autorizar_operacion(
    conn: Connection,
    id_cuenta: int,
    id_canal: int,
    tipo: str,
    monto: Any,
    *,
    fecha_hora: datetime | None = None,
    comision_aplicada: Decimal | None = None,
    capas: CapasAutorizacion | None = None,
) -> Fila:
    """Ejecuta Transacciones.usp_AutorizarOperacion.

    Los consumidores ATM llaman sin `capas`: la llamada y su resultado no cambian.
    """

    lote = """
        SET NOCOUNT ON;

        DECLARE
            @CodigoRespuesta char(2),
            @Mensaje nvarchar(400),
            @Comision decimal(18, 2),
            @Ahora datetime2 = ?;
        DECLARE @Cuenta int = ?, @Canal int = ?, @Tipo varchar(30) = ?, @Importe decimal(18,2) = ?;

        IF EXISTS (
            SELECT 1 FROM Cuentas.Cuenta c WITH (UPDLOCK, HOLDLOCK)
            JOIN Clientes.Cliente cl WITH (HOLDLOCK) ON cl.IdCliente=c.IdCliente
            JOIN Transacciones.TipoTransaccion t ON t.CodigoTipo=@Tipo AND t.Naturaleza='D'
            WHERE c.IdCuenta=@Cuenta AND cl.Estado='Bloqueado'
        )
        BEGIN
            SET @CodigoRespuesta='05';
            SET @Mensaje=N'El cliente está bloqueado.';
            SET @Comision=0;
        END
        ELSE EXEC Transacciones.usp_AutorizarOperacion
            @IdCuenta = @Cuenta,
            @IdCanal = @Canal,
            @TipoTransaccion = @Tipo,
            @Monto = @Importe,
            @FechaHora = @Ahora,
            @CodigoRespuesta = @CodigoRespuesta OUTPUT,
            @Mensaje = @Mensaje OUTPUT,
            @Comision = @Comision OUTPUT;

        SELECT
            @CodigoRespuesta AS CodigoRespuesta,
            @Mensaje AS Mensaje,
            @Comision AS Comision;
        """
    parametros: tuple[Any, ...] = (
        fecha_hora if fecha_hora is not None else ahora_ecuador(),
        id_cuenta,
        id_canal,
        tipo,
        monto,
    )
    # Argumentos opcionales en el mismo orden en el texto y en los parámetros.
    extra: list[str] = []
    if comision_aplicada is not None:
        extra.append("@ComisionAplicada = ?")
        parametros += (comision_aplicada,)
    if capas is not None:
        extra += [
            "@IdFechaContable = ?",
            "@AplicarLimiteInstitucional = ?",
            "@GruposLimite = ?",
            "@IdAgenciaLimite = ?",
            "@IdClientePresentante = ?",
            "@RequiereAprobacion = @RequiereAprobacion OUTPUT",
            "@CapaLimite = @CapaLimite OUTPUT",
        ]
        lote = lote.replace(
            "@Comision decimal(18, 2),",
            "@Comision decimal(18, 2), @RequiereAprobacion bit, @CapaLimite varchar(12),",
            1,
        ).replace(
            "@Comision AS Comision;",
            "@Comision AS Comision, @RequiereAprobacion AS RequiereAprobacion,"
            " @CapaLimite AS CapaLimite;",
            1,
        )
        parametros += (
            capas.id_fecha_contable,
            capas.aplicar_limite_institucional,
            json.dumps(list(capas.grupos_limite)),
            capas.id_agencia_limite,
            capas.id_cliente_presentante,
        )
    if extra:
        lote = lote.replace(
            "@Comision = @Comision OUTPUT;",
            "@Comision = @Comision OUTPUT, " + ", ".join(extra) + ";",
            1,
        )
    return ejecutar_con_salidas(conn, lote, parametros)


def insertar_transaccion(
    conn: Connection,
    datos: dict[str, Any],
) -> int:
    """Inserta una transacción y devuelve su identificador.

    `id_tarjeta` e `id_atm` son opcionales: solo el canal ATM los informa.
    """

    datos = {"id_tarjeta": None, "id_atm": None, **datos}
    fila = conn.execute(
        text(
            """
            SET NOCOUNT ON;

            DECLARE @ids TABLE (Id bigint);
            DECLARE @Ahora datetime2 = :fecha_hora;

            INSERT INTO Transacciones.Transaccion (
                NumeroComprobante,
                Secuencial,
                RegistroUnico,
                NumeroAutorizacion,
                MTI,
                CodigoProcesamiento,
                STAN,
                RRN,
                TipoOperacion,
                TipoTransaccion,
                IdCuenta,
                IdCuentaDestino,
                IdCanal,
                IdAgencia,
                IdJornadaCaja,
                IdTarjeta,
                IdATM,
                IdTransaccionRelacionada,
                Monto,
                CodigoPaisOrigen,
                FechaHoraSistema,
                FechaRegistro,
                CodigoRespuesta,
                DireccionIP,
                Estado,
                CreadoPor,
                IdFechaContable,
                FechaSistema,
                HoraSistema,
                FechaDispositivo,
                HoraDispositivo
            )
            OUTPUT INSERTED.IdTransaccion INTO @ids
            VALUES (
                :numero_comprobante,
                :secuencial,
                :registro_unico,
                :numero_autorizacion,
                :mti,
                :codigo_procesamiento,
                :stan,
                :rrn,
                :tipo_operacion,
                :tipo_transaccion,
                :id_cuenta,
                :id_cuenta_destino,
                :id_canal,
                :id_agencia,
                :id_jornada,
                :id_tarjeta,
                :id_atm,
                :id_relacionada,
                :monto,
                :codigo_pais,
                @Ahora,
                @Ahora,
                :codigo_respuesta,
                :ip,
                :estado,
                :creado_por,
                :id_fecha_contable,
                CAST(@Ahora AS date),
                CAST(@Ahora AS time),
                CAST(@Ahora AS date),
                CAST(@Ahora AS time)
            );

            SELECT Id FROM @ids;
            """
        ),
        datos,
    ).first()

    if fila is None:
        raise RuntimeError("La BD no devolvió el id de la transacción")

    return int(fila[0])


def aplicar_movimiento_cuenta(
    conn: Connection,
    id_transaccion: int,
    id_cuenta: int,
    tipo: str,
    rol: str | None,
    monto: Any,
    id_fecha_contable: int,
    *,
    avisar: bool = True,
) -> int:
    """Aplica el movimiento de crédito o débito a la cuenta."""

    salida = ejecutar_con_salidas(
        conn,
        """
        SET NOCOUNT ON;

        DECLARE @IdMovimiento bigint;

        EXEC Cuentas.usp_AplicarMovimientoCuenta
            @IdTransaccion = ?,
            @IdCuenta = ?,
            @TipoMovimiento = ?,
            @RolCuenta = ?,
            @Monto = ?,
            @IdFechaContable = ?,
            @IdMovimiento = @IdMovimiento OUTPUT;

        SELECT @IdMovimiento AS IdMovimiento;
        """,
        (
            id_transaccion,
            id_cuenta,
            tipo,
            rol,
            monto,
            id_fecha_contable,
        ),
    )

    id_movimiento = int(salida["IdMovimiento"])
    # Único punto por el que pasa todo movimiento: el aviso va en su transacción
    if avisar:
        eventos.movimiento(conn, id_movimiento)
    return id_movimiento


def tipo_transaccion(conn: Connection, codigo: str) -> dict | None:
    """Fila de Transacciones.TipoTransaccion: naturaleza contable ('C' crédito, 'D' débito),
    si afecta saldo y su estado. Es la fuente de verdad de cada tipo de operación."""
    fila = (
        conn.execute(
            text(
                """
                SELECT CodigoTipo, Naturaleza, AfectaSaldo, Estado
                FROM Transacciones.TipoTransaccion
                WHERE CodigoTipo = :codigo
                """
            ),
            {"codigo": codigo},
        )
        .mappings()
        .first()
    )
    return dict(fila) if fila else None


def id_tipo_movimiento_caja(
    conn: Connection,
    codigo: str,
    naturaleza: str,
) -> int | None:
    """Obtiene el identificador del tipo de movimiento de caja."""

    valor = conn.execute(
        text(
            """
            SELECT IdTipoMovimientoCaja
            FROM Caja.TipoMovimientoCaja
            WHERE Codigo = :codigo AND Estado = 'A' AND Naturaleza = :naturaleza
            """
        ),
        {"codigo": codigo, "naturaleza": naturaleza},
    ).scalar()

    return int(valor) if valor is not None else None


def insertar_movimiento_caja(
    conn: Connection,
    id_transaccion: int,
    id_jornada: int,
    id_agencia: str,
    id_tipo: int,
    monto: Any,
    observacion: str | None,
    id_asiento: int | None,
    id_fecha_contable: int,
    desglose_json: str | None = None,
) -> None:
    """Registra el movimiento físico de caja."""

    conn.execute(
        text(
            """
            DECLARE @NoCountAnterior bit = CASE WHEN @@OPTIONS & 512 = 512 THEN 1 ELSE 0 END;
            SET NOCOUNT ON;
            DECLARE @Movimiento TABLE (IdMovimientoCaja bigint NOT NULL);
            DECLARE @Desglose nvarchar(max) = :desglose;

            BEGIN TRY
            INSERT INTO Caja.MovimientosCaja (
                IdTransaccion,
                IdJornadaCaja,
                IdAgencia,
                IdTipoMovimiento,
                Monto,
                FechaHora,
                Observacion,
                IdAsientoContable,
                IdFechaContable
            )
            OUTPUT INSERTED.IdMovimientoCaja INTO @Movimiento
            VALUES (
                :id_transaccion,
                :id_jornada,
                :id_agencia,
                :id_tipo,
                :monto,
                (SELECT FechaHoraSistema FROM Transacciones.Transaccion
                 WHERE IdTransaccion = :id_transaccion),
                :observacion,
                :id_asiento,
                :id_fecha_contable
            );

            IF @Desglose IS NOT NULL
            BEGIN
                INSERT INTO Caja.MovimientoCajaDenominacion
                    (IdMovimientoCaja, IdDenominacion, Cantidad)
                SELECT m.IdMovimientoCaja,p.IdDenominacion,p.Cantidad
                FROM @Movimiento m
                CROSS JOIN OPENJSON(@Desglose) WITH (IdDenominacion int, Cantidad int) p;

                IF NOT EXISTS (
                    SELECT 1
                    FROM @Movimiento m
                    JOIN Caja.MovimientoCajaDenominacion p ON p.IdMovimientoCaja=m.IdMovimientoCaja
                    JOIN Catalogo.Denominacion d ON d.IdDenominacion=p.IdDenominacion
                    GROUP BY m.IdMovimientoCaja
                    HAVING SUM(d.Valor * p.Cantidad)=:monto
                )
                    THROW 57898, N'El desglose físico no coincide con el movimiento de Caja.', 1;
            END;
            END TRY
            BEGIN CATCH
                IF @NoCountAnterior=0 SET NOCOUNT OFF;
                THROW;
            END CATCH;
            IF @NoCountAnterior=0 SET NOCOUNT OFF;
            """
        ),
        {
            "id_transaccion": id_transaccion,
            "id_jornada": id_jornada,
            "id_agencia": id_agencia,
            "id_tipo": id_tipo,
            "monto": monto,
            "observacion": observacion,
            "id_asiento": id_asiento,
            "id_fecha_contable": id_fecha_contable,
            "desglose": desglose_json,
        },
    )


def comision_de(
    conn: Connection,
    id_transaccion: int,
) -> Any:
    """Obtiene la comisión total de una transacción."""

    return conn.execute(
        text(
            """
            SELECT COALESCE(SUM(MontoAplicado), 0)
            FROM Transacciones.TransaccionComision
            WHERE IdTransaccion = :id
            """
        ),
        {"id": id_transaccion},
    ).scalar_one()


# --- TRX-03: reverso de transacciones ----------


def existe_reverso(conn: Connection, id_transaccion: int) -> bool:
    valor = conn.execute(
        text(
            """
            SELECT TOP (1) 1
            FROM Transacciones.Transaccion WITH (UPDLOCK, HOLDLOCK)
            WHERE IdTransaccionRelacionada = :id
              AND TipoOperacion = 'Reverso'
            """
        ),
        {"id": id_transaccion},
    ).scalar()

    return valor is not None


def movimientos_de_transaccion(
    conn: Connection,
    id_transaccion: int,
) -> list[Fila]:
    filas = conn.execute(
        text(
            """
            SELECT
                IdMovimiento,
                IdCuenta,
                TipoMovimiento,
                RolCuenta,
                Monto
            FROM Cuentas.MovimientoTransaccion
            WHERE IdTransaccion = :id
            ORDER BY IdMovimiento
            """
        ),
        {"id": id_transaccion},
    ).mappings()

    return [dict(fila) for fila in filas]


def movimiento_caja_de_transaccion(
    conn: Connection,
    id_transaccion: int,
) -> Fila | None:
    fila = (
        conn.execute(
            text(
                """
                SELECT TOP (1)
                    mc.IdJornadaCaja,
                    mc.IdAgencia,
                    mc.Monto,
                    tm.Codigo,
                    tm.Naturaleza
                FROM Caja.MovimientosCaja AS mc
                JOIN Caja.TipoMovimientoCaja AS tm
                    ON tm.IdTipoMovimientoCaja = mc.IdTipoMovimiento
                WHERE mc.IdTransaccion = :id
                """
            ),
            {"id": id_transaccion},
        )
        .mappings()
        .first()
    )

    return dict(fila) if fila is not None else None


def marcar_reversada(
    conn: Connection,
    id_transaccion: int,
) -> bool:
    resultado = conn.execute(
        text(
            """
            UPDATE Transacciones.Transaccion
            SET Estado = 'Reversada'
            WHERE IdTransaccion = :id
              AND Estado = 'Completada'
              AND TipoOperacion = 'Normal'
            """
        ),
        {"id": id_transaccion},
    )

    return resultado.rowcount == 1
