import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, text

from app.core.api.errors import problema
from app.core.database.db import get_engine
from app.core.database.procedimientos import ejecutar_con_salidas
from app.core.security.auth import normalizar_roles
from app.modules.auth.agencias_repository import ASIGNADO_A_AGENCIA
from app.modules.contabilidad import service as contabilidad

logger = logging.getLogger(__name__)

Fila = dict[str, Any]


def autorizacion_retiro_vigente(
    conn: Connection,
    cuenta: int,
    presentante: int,
    rol: str,
    fecha: date,
    relacion: int | None,
    version: int | None,
) -> bool:
    """Conserva la autorización y su vínculo exacto hasta terminar el débito."""
    return (
        conn.scalar(
            text("""
        SELECT TOP (1) 1 FROM Cuentas.CuentaAutorizado WITH (HOLDLOCK)
        WHERE IdCuenta=:cuenta AND IdClienteAutorizado=:persona AND Rol=:rol
          AND RevocadoEn IS NULL AND FechaInicio<=:fecha
          AND (FechaFin IS NULL OR FechaFin>=:fecha)
          AND (IdClienteRelacion=:relacion OR (IdClienteRelacion IS NULL AND :relacion IS NULL))
          AND (IdVersionRepresentacion=:version OR (IdVersionRepresentacion IS NULL AND :version IS NULL))
    """),
            {
                "cuenta": cuenta,
                "persona": presentante,
                "rol": rol,
                "fecha": fecha,
                "relacion": relacion,
                "version": version,
            },
        )
        == 1
    )


def _filas(conn: Connection, sql: str, parametros: dict[str, Any]) -> list[Fila]:
    return [dict(fila) for fila in conn.execute(text(sql), parametros).mappings()]


def _fila(conn: Connection, sql: str, parametros: dict[str, Any]) -> Fila | None:
    fila = conn.execute(text(sql), parametros).mappings().first()
    return dict(fila) if fila is not None else None


# --- CAJ-01 cajas físicas ------------------------------------------------------------

_CAJAS = """
SELECT IdCajaFisica, IdAgencia, CodigoCaja, Estado, DescripcionEstado,
       LimiteEfectivoCaja
FROM Caja.CajaFisica
WHERE 1 = 1
"""
_FILTROS_CAJAS = {
    "id_agencia": " AND IdAgencia = :id_agencia",
    "activa": " AND Estado = :activa",
}


def listar_cajas_fisicas(
    conn: Connection, id_agencia: str | None, activa: bool | None
) -> list[Fila]:
    parametros = {
        clave: valor
        for clave, valor in {"id_agencia": id_agencia, "activa": activa}.items()
        if valor is not None
    }
    sql = (
        _CAJAS
        + "".join(_FILTROS_CAJAS[clave] for clave in parametros)
        + " ORDER BY IdAgencia, CodigoCaja"
    )
    return _filas(conn, sql, parametros)


def insertar_caja_fisica(
    conn: Connection,
    id_agencia: str,
    codigo: str,
    estado: bool,
    descripcion: str | None,
) -> Fila:
    fila = (
        conn.execute(
            text("""
            INSERT Caja.CajaFisica (IdAgencia, CodigoCaja, Estado, DescripcionEstado, RequiereLimiteApertura)
            OUTPUT INSERTED.IdCajaFisica, INSERTED.IdAgencia, INSERTED.CodigoCaja,
                   INSERTED.Estado, INSERTED.DescripcionEstado, INSERTED.LimiteEfectivoCaja
            VALUES (:agencia, :codigo, :estado, :descripcion, 1)
        """),
            {
                "agencia": id_agencia,
                "codigo": codigo,
                "estado": estado,
                "descripcion": descripcion,
            },
        )
        .mappings()
        .one()
    )
    return dict(fila)


# --- CAJ-02: Consulta de jornadas ------------------------------------

_ORDEN_JORNADAS = {
    "idJornadaCaja": "IdJornadaCaja",
    "idUsuario": "IdUsuario",
    "idCajaFisica": "IdCajaFisica",
    "idAgencia": "IdAgencia",
    "fechaHoraApertura": "FechaHoraApertura",
    "fechaHoraCierre": "FechaHoraCierre",
    "dineroInicial": "DineroInicial",
    "estado": "Estado",
}

_BASE_JORNADAS = """
FROM Caja.JornadasCaja
WHERE 1 = 1
"""

_FILTROS_JORNADAS = {
    "id_agencia": " AND IdAgencia = :id_agencia",
    "id_usuario": " AND IdUsuario = :id_usuario",
    "estado": " AND Estado = :estado",
    "desde": " AND FechaHoraApertura >= :desde",
    "hasta_exclusivo": " AND FechaHoraApertura < :hasta_exclusivo",
}


def listar_jornadas(
    conn: Connection,
    *,
    id_agencia: str | None,
    id_usuario: int | None,
    estado: str | None,
    desde: date | None,
    hasta: date | None,
    page: int,
    page_size: int,
    sort: str,
) -> tuple[list[Fila], int]:
    """Consulta jornadas con filtros, paginación y orden seguro."""

    campo, direccion = sort.split(",", maxsplit=1)

    # Los nombres de columnas nunca provienen directamente del usuario.
    columna = _ORDEN_JORNADAS[campo]
    orden = direccion.upper()

    parametros: dict[str, Any] = {}

    if id_agencia is not None:
        parametros["id_agencia"] = id_agencia

    if id_usuario is not None:
        parametros["id_usuario"] = id_usuario

    if estado is not None:
        parametros["estado"] = estado

    if desde is not None:
        parametros["desde"] = desde

    if hasta is not None:
        # Límite superior exclusivo para incluir todo el día.
        parametros["hasta_exclusivo"] = hasta + timedelta(days=1)

    filtros = "".join(
        fragmento
        for clave, fragmento in _FILTROS_JORNADAS.items()
        if clave in parametros
    )

    where_sql = _BASE_JORNADAS + filtros

    total = conn.execute(
        text("SELECT COUNT_BIG(*) " + where_sql),
        parametros,
    ).scalar_one()

    parametros_pagina = {
        **parametros,
        "offset": (page - 1) * page_size,
        "page_size": page_size,
    }

    # IdJornadaCaja desempata para garantizar paginación estable.
    desempate = "" if campo == "idJornadaCaja" else ", IdJornadaCaja DESC"

    sql = f"""
    SELECT
        IdJornadaCaja,
        IdUsuario,
        IdCajaFisica,
        RTRIM(IdAgencia) AS IdAgencia,
        FechaHoraApertura,
        FechaHoraCierre,
        DineroInicial,
        Estado,
        Observacion
    {where_sql}
    ORDER BY {columna} {orden}{desempate}
    OFFSET :offset ROWS
    FETCH NEXT :page_size ROWS ONLY
    """

    filas = _filas(conn, sql, parametros_pagina)

    return filas, int(total)


# --- CAJ-05: detalle de jornada ---

_COLUMNAS_JORNADA = """
IdJornadaCaja, IdUsuario, IdCajaFisica, IdAgencia, FechaHoraApertura,
FechaHoraCierre, DineroInicial, Estado, Observacion
"""


def obtener_jornada(
    conn: Connection,
    id_jornada: int,
    bloquear: bool = False,
) -> Fila | None:
    consulta_normal = """
        SELECT
            IdJornadaCaja, IdUsuario, IdCajaFisica, IdAgencia,
            FechaHoraApertura, FechaHoraCierre, DineroInicial,
            Estado, Observacion
        FROM Caja.JornadasCaja
        WHERE IdJornadaCaja = :id
    """

    consulta_bloqueada = """
        SELECT
            IdJornadaCaja, IdUsuario, IdCajaFisica, IdAgencia,
            FechaHoraApertura, FechaHoraCierre, DineroInicial,
            Estado, Observacion
        FROM Caja.JornadasCaja WITH (UPDLOCK, HOLDLOCK)
        WHERE IdJornadaCaja = :id
    """

    consulta = consulta_bloqueada if bloquear else consulta_normal
    return _fila(conn, consulta, {"id": id_jornada})


# --- CAJ-08: dotaciones de la jornada ----------


def listar_dotaciones(conn: Connection, id_jornada: int) -> list[Fila]:
    return _filas(
        conn,
        """
        SELECT
            IdDotacionCaja,
            IdJornadaCaja,
            IdBoveda,
            TipoDotacion,
            Monto,
            IdMovimientoBoveda,
            IdAsientoContable,
            Estado,
            AutorizadoPor
        FROM Caja.DotacionesCaja
        WHERE IdJornadaCaja = :id
        ORDER BY IdDotacionCaja
        """,
        {"id": id_jornada},
    )


# --- CAJ-12: movimientos de caja ----------


_MOVIMIENTOS = """
SELECT mc.IdMovimientoCaja, mc.IdTransaccion, mc.IdJornadaCaja,
       mc.IdTipoMovimiento, tm.Codigo AS CodigoTipoMovimiento,
       tm.Naturaleza, mc.Monto, mc.FechaHora, mc.Observacion,
       mc.IdAsientoContable, t.TipoTransaccion, t.TipoOperacion,
       t.Estado AS EstadoTransaccion, t.IdTransaccionRelacionada
FROM Caja.MovimientosCaja mc
JOIN Caja.TipoMovimientoCaja tm
  ON tm.IdTipoMovimientoCaja = mc.IdTipoMovimiento
LEFT JOIN Transacciones.Transaccion t ON t.IdTransaccion = mc.IdTransaccion
WHERE mc.IdJornadaCaja = :id
"""


ORDEN_MOVIMIENTOS = {
    "fechaHora": "mc.FechaHora",
    "monto": "mc.Monto",
    "idMovimientoCaja": "mc.IdMovimientoCaja",
}


def listar_movimientos(
    conn: Connection,
    id_jornada: int,
    orden: tuple[str, str],
    offset: int,
    limite: int,
) -> tuple[list[Fila], int]:
    columna = ORDEN_MOVIMIENTOS[orden[0]]
    direccion = "DESC" if orden[1] == "desc" else "ASC"

    total = conn.execute(
        text(
            """
            SELECT COUNT_BIG(*)
            FROM Caja.MovimientosCaja
            WHERE IdJornadaCaja = :id
            """
        ),
        {"id": id_jornada},
    ).scalar_one()

    # Columna y direccion proceden de valores permitidos.
    orden_sql = f" ORDER BY {columna} {direccion}, mc.IdMovimientoCaja {direccion}"

    # La consulta solo incorpora identificadores validados.
    consulta = (
        _MOVIMIENTOS + orden_sql + " OFFSET :offset ROWS FETCH NEXT :limite ROWS ONLY"
    )

    filas = _filas(
        conn,
        consulta,
        {"id": id_jornada, "offset": offset, "limite": limite},
    )
    return filas, int(total)


# --- CAJ-14: consultar cuadre ----------


def obtener_cuadre_de_jornada(
    conn: Connection,
    id_jornada: int,
    bloquear: bool = False,
) -> Fila | None:
    consulta_normal = """
        SELECT TOP (1)
            IdCuadreCaja, IdJornadaCaja, IdUsuario, FechaHoraCuadre,
            SaldoInicial, TotalDotaciones, TotalDepositos, TotalRetiros,
            TotalPagos, TotalDevolucionesBoveda, SaldoFinalFisico,
            DiferenciaDinero, EstadoCuadre, IdAutorizadoPor,
            IdFechaContable, Observaciones, BorradorConteo
        FROM Caja.CuadreCaja
        WHERE IdJornadaCaja = :id
        ORDER BY IdCuadreCaja
    """

    consulta_bloqueada = """
        SELECT TOP (1)
            IdCuadreCaja, IdJornadaCaja, IdUsuario, FechaHoraCuadre,
            SaldoInicial, TotalDotaciones, TotalDepositos, TotalRetiros,
            TotalPagos, TotalDevolucionesBoveda, SaldoFinalFisico,
            DiferenciaDinero, EstadoCuadre, IdAutorizadoPor,
            IdFechaContable, Observaciones, BorradorConteo
        FROM Caja.CuadreCaja WITH (UPDLOCK, HOLDLOCK)
        WHERE IdJornadaCaja = :id
        ORDER BY IdCuadreCaja
    """

    consulta = consulta_bloqueada if bloquear else consulta_normal
    return _fila(conn, consulta, {"id": id_jornada})


# --- CAJ-06: cancelación de jornada ----------


def jornada_tiene_actividad(
    conn: Connection,
    id_jornada: int,
) -> bool:
    """Comprueba dotaciones, movimientos, transacciones y cuadre."""
    fila = _fila(
        conn,
        """
        SELECT CASE WHEN
            EXISTS (
                SELECT 1
                FROM Caja.DotacionesCaja
                WHERE IdJornadaCaja = :id
            )
            OR EXISTS (
                SELECT 1
                FROM Caja.MovimientosCaja
                WHERE IdJornadaCaja = :id
            )
            OR EXISTS (
                SELECT 1
                FROM Caja.CuadreCaja
                WHERE IdJornadaCaja = :id
            )
            OR EXISTS (
                SELECT 1
                FROM Caja.DevolucionesCaja
                WHERE IdJornadaCaja = :id
            )
            OR EXISTS (
                SELECT 1
                FROM Transacciones.Transaccion
                WHERE IdJornadaCaja = :id
            )
            OR EXISTS (
                SELECT 1
                FROM Transacciones.OperacionInusual
                WHERE IdJornadaCaja = :id
            )
        THEN 1 ELSE 0 END AS Actividad
        """,
        {"id": id_jornada},
    )

    return bool(fila and fila["Actividad"])


def cancelar_jornada(
    conn: Connection,
    id_jornada: int,
    motivo: str,
) -> bool:
    resultado = conn.execute(
        text(
            """
            UPDATE Caja.JornadasCaja
            SET
                Estado = 'CANCELADA',
                FechaHoraCierre = CAST(
                    SYSDATETIMEOFFSET()
                    AT TIME ZONE 'SA Pacific Standard Time'
                    AS datetime2
                ),
                Observacion = :motivo
            WHERE
                IdJornadaCaja = :id
                AND Estado = 'ABIERTA'
            """
        ),
        {
            "id": id_jornada,
            "motivo": motivo,
        },
    )

    return resultado.rowcount == 1


# --- CAJ-03: apertura de jornada ----------


def obtener_caja_fisica(
    conn: Connection,
    id_caja: int,
) -> Fila | None:
    return _fila(
        conn,
        """
        SELECT IdCajaFisica, IdAgencia, CodigoCaja, Estado, LimiteEfectivoCaja, RequiereLimiteApertura
        FROM Caja.CajaFisica WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCajaFisica = :id
        """,
        {"id": id_caja},
    )


def agencia_activa(conn: Connection, id_agencia: str) -> bool:
    """Bloqueo compartido hasta el fin de la apertura: la baja de la agencia espera."""
    return (
        conn.scalar(
            text(
                "SELECT 1 FROM Organizacion.Agencia WITH (HOLDLOCK) "
                "WHERE IdAgencia = :id AND Estado = 'A'"
            ),
            {"id": id_agencia},
        )
        == 1
    )


def jornada_abierta_de_usuario(
    conn: Connection,
    id_usuario: int,
    bloquear: bool = True,
) -> Fila | None:
    if bloquear:
        consulta = """
            SELECT TOP (1) *
            FROM Caja.JornadasCaja WITH (UPDLOCK, HOLDLOCK)
            WHERE IdUsuario = :id_usuario
              AND Estado = 'ABIERTA'
            ORDER BY IdJornadaCaja DESC
        """
    else:
        consulta = """
            SELECT TOP (1) *
            FROM Caja.JornadasCaja
            WHERE IdUsuario = :id_usuario
              AND Estado = 'ABIERTA'
            ORDER BY IdJornadaCaja DESC
        """

    return _fila(
        conn,
        consulta,
        {"id_usuario": id_usuario},
    )


def jornada_abierta_de_caja(
    conn: Connection,
    id_caja: int,
) -> Fila | None:
    return _fila(
        conn,
        """
        SELECT TOP (1) *
        FROM Caja.JornadasCaja WITH (UPDLOCK, HOLDLOCK)
        WHERE IdCajaFisica = :id_caja
          AND Estado = 'ABIERTA'
        ORDER BY IdJornadaCaja DESC
        """,
        {"id_caja": id_caja},
    )


def insertar_jornada(
    conn: Connection,
    id_usuario: int,
    id_caja: int,
    id_agencia: str,
    dinero_inicial: Any,
    observacion: str | None,
) -> int:
    resultado = conn.execute(
        text(
            """
            SET NOCOUNT ON;

            DECLARE @ids TABLE (Id int);

            INSERT INTO Caja.JornadasCaja (
                IdUsuario,
                IdCajaFisica,
                IdAgencia,
                FechaHoraApertura,
                DineroInicial,
                Estado,
                Observacion
            )
            OUTPUT INSERTED.IdJornadaCaja INTO @ids
            VALUES (
                :id_usuario,
                :id_caja,
                :id_agencia,
                CAST(
                    SYSDATETIMEOFFSET()
                    AT TIME ZONE 'SA Pacific Standard Time'
                    AS datetime2
                ),
                :dinero_inicial,
                'ABIERTA',
                :observacion
            );

            SELECT Id FROM @ids;
            """
        ),
        {
            "id_usuario": id_usuario,
            "id_caja": id_caja,
            "id_agencia": id_agencia,
            "dinero_inicial": dinero_inicial,
            "observacion": observacion,
        },
    ).first()

    if resultado is None:
        raise RuntimeError("La BD no devolvió el id de la jornada")

    return int(resultado[0])


# --- CAJ-07: dotación ----------


def id_fecha_contable(conn: Connection, fecha_hora: datetime | None = None) -> int:
    """Resuelve el calendario SQL con hora de Ecuador, sin usar GETDATE()."""
    return contabilidad.resolver_id_fecha_contable(
        conn, fecha_hora if fecha_hora is not None else contabilidad.ahora_ecuador()
    )


def exigir_jornada_en_dia_contable(
    conn: Connection, jornada: Fila, ahora: datetime | None = None
) -> None:
    apertura = id_fecha_contable(conn, jornada["FechaHoraApertura"])
    if apertura != id_fecha_contable(conn, ahora):
        raise problema(
            409,
            "JORNADA_FUERA_DE_CORTE",
            "La jornada superó su corte contable. Debe cerrarla.",
        )


def autorizadores_dotacion(
    agencia: str, solicitante: int, autorizado: int | None = None
) -> list[Fila]:
    with get_engine("seguridad").connect() as conn:
        filas = _filas(
            conn,
            "SELECT u.UsuarioID, u.RolesWorkOS,"  # nosec B608 - fragmentos SQL constantes; valores parametrizados
            " LTRIM(RTRIM(CONCAT(u.Nombres, ' ', u.Apellidos))) AS NombreCompleto"
            " FROM Organizacion.Usuarios u"
            " WHERE u.Estado = 'Activo' AND u.KeyUsuario IS NOT NULL"
            " AND u.UsuarioID <> :solicitante"
            " AND (:autorizado IS NULL OR u.UsuarioID = :autorizado)"
            f" AND ({ASIGNADO_A_AGENCIA}"
            " OR ',' + COALESCE(u.RolesWorkOS, '') + ',' LIKE '%,ADMIN,%')"
            " ORDER BY NombreCompleto, u.UsuarioID",
            {"agencia": agencia, "solicitante": solicitante, "autorizado": autorizado},
        )
    return [
        fila
        for fila in filas
        if {"SUPERVISOR", "ADMIN"}
        & set(normalizar_roles((fila["RolesWorkOS"] or "").split(","), None))
    ]


def limite_efectivo_caja(conn: Connection, id_caja: int) -> Decimal | None:
    return conn.scalar(
        text("SELECT LimiteEfectivoCaja FROM Caja.CajaFisica WHERE IdCajaFisica = :id"),
        {"id": id_caja},
    )


def preparar_dotacion_inicial(conn: Connection, jornada: int, monto: Decimal) -> None:
    aplicada = conn.scalar(
        text("""
            SELECT TOP (1) IdDotacionCaja FROM Caja.DotacionesCaja WITH (UPDLOCK, HOLDLOCK)
            WHERE IdJornadaCaja = :id AND TipoDotacion = 'INICIAL' AND Estado <> 'ANULADA'
        """),
        {"id": jornada},
    )
    if aplicada is not None:
        raise problema(
            409,
            "DOTACION_INICIAL_YA_CONFIRMADA",
            "La jornada ya tiene dotación inicial.",
        )

    cuadre = conn.scalar(
        text(
            "SELECT TOP (1) 1 FROM Caja.CuadreCaja WHERE IdJornadaCaja = :id AND SaldoInicial <> :monto"
        ),
        {"id": jornada, "monto": monto},
    )
    if cuadre is not None:
        raise problema(
            409,
            "DOTACION_INICIAL_CUADRE_EXISTENTE",
            "El cuadre de la jornada ya registró un saldo inicial diferente.",
        )

    # El procedimiento usa DineroInicial como saldo de apertura al aplicar la INICIAL.
    conn.execute(
        text(
            "UPDATE Caja.JornadasCaja SET DineroInicial = :monto WHERE IdJornadaCaja = :id"
        ),
        {"monto": monto, "id": jornada},
    )


def vincular_asiento_dotacion(conn: Connection, dotacion: int, asiento: int) -> None:
    actualizado = conn.execute(
        text("""
            UPDATE Caja.DotacionesCaja SET IdAsientoContable = :asiento
            OUTPUT inserted.IdDotacionCaja
            WHERE IdDotacionCaja = :id AND IdAsientoContable IS NULL
        """),
        {"asiento": asiento, "id": dotacion},
    ).scalar_one_or_none()
    if actualizado is None:
        raise RuntimeError("No se pudo enlazar el asiento a la dotación.")


def registrar_dotacion(
    conn: Connection,
    id_jornada: int,
    id_boveda: int,
    autorizado_por: int,
    tipo: str,
    desglose_json: str,
    observacion: str | None,
    id_fecha_contable: int,
) -> Fila:
    return ejecutar_con_salidas(
        conn,
        """
        SET NOCOUNT ON;

        DECLARE @IdDotacionCaja int,
                @IdMovimientoBoveda bigint,
                @BovedaBajoMinimo bit;

        EXEC Caja.usp_RegistrarDotacionCaja
            @IdJornadaCaja = ?,
            @IdBoveda = ?,
            @AutorizadoPor = ?,
            @TipoDotacion = ?,
            @DesgloseJson = ?,
            @Observacion = ?,
            @IdFechaContable = ?,
            @IdDotacionCaja = @IdDotacionCaja OUTPUT,
            @IdMovimientoBoveda = @IdMovimientoBoveda OUTPUT,
            @BovedaBajoMinimo = @BovedaBajoMinimo OUTPUT;

        SELECT
            @IdDotacionCaja AS IdDotacionCaja,
            @IdMovimientoBoveda AS IdMovimientoBoveda,
            @BovedaBajoMinimo AS BovedaBajoMinimo;
        """,
        (
            id_jornada,
            id_boveda,
            autorizado_por,
            tipo,
            desglose_json,
            observacion,
            id_fecha_contable,
        ),
    )


def obtener_dotacion(
    conn: Connection,
    id_dotacion: int,
) -> Fila | None:
    return _fila(
        conn,
        """
        SELECT *
        FROM Caja.DotacionesCaja
        WHERE IdDotacionCaja = :id
        """,
        {"id": id_dotacion},
    )


# --- CAJ-13: generar cuadre ----------


def calcular_totales(conn: Connection, id_jornada: int) -> Fila | None:
    """Calcula los totales del cuadre a partir de movimientos reales.

    Depósitos incluye el aporte a certificados y retiros el pago de su redención (E7-10):
    son efectivo de la caja. Debe coincidir con `Caja.trg_CuadreCaja_Totales`.
    """
    return _fila(
        conn,
        """
        SELECT
            j.DineroInicial AS SaldoInicial,
            COALESCE((
                SELECT SUM(d.Monto)
                FROM Caja.DotacionesCaja d
                WHERE d.IdJornadaCaja = j.IdJornadaCaja
                  AND d.TipoDotacion = 'ADICIONAL'
                  AND d.Estado <> 'ANULADA'
            ), 0) AS TotalDotaciones,
            COALESCE((
                SELECT SUM(
                    CASE WHEN tm.Naturaleza = 'I'
                         THEN mc.Monto ELSE -mc.Monto END
                )
                FROM Caja.MovimientosCaja mc
                JOIN Caja.TipoMovimientoCaja tm
                    ON tm.IdTipoMovimientoCaja = mc.IdTipoMovimiento
                JOIN Transacciones.Transaccion t
                    ON t.IdTransaccion = mc.IdTransaccion
                WHERE mc.IdJornadaCaja = j.IdJornadaCaja
                  AND t.TipoTransaccion IN ('Deposito', 'Aporte_Certificado')
            ), 0) AS TotalDepositos,
            COALESCE((
                SELECT SUM(
                    CASE WHEN tm.Naturaleza = 'I'
                         THEN mc.Monto ELSE -mc.Monto END
                )
                FROM Caja.MovimientosCaja mc
                JOIN Caja.TipoMovimientoCaja tm
                    ON tm.IdTipoMovimientoCaja = mc.IdTipoMovimiento
                JOIN Transacciones.Transaccion t
                    ON t.IdTransaccion = mc.IdTransaccion
                WHERE mc.IdJornadaCaja = j.IdJornadaCaja
                  AND t.TipoTransaccion = 'Pago_Credito'
            ), 0) AS TotalPagos,
            COALESCE((
                SELECT SUM(
                    CASE WHEN tm.Naturaleza = 'E'
                         THEN mc.Monto ELSE -mc.Monto END
                )
                FROM Caja.MovimientosCaja mc
                JOIN Caja.TipoMovimientoCaja tm
                    ON tm.IdTipoMovimientoCaja = mc.IdTipoMovimiento
                JOIN Transacciones.Transaccion t
                    ON t.IdTransaccion = mc.IdTransaccion
                WHERE mc.IdJornadaCaja = j.IdJornadaCaja
                  AND t.TipoTransaccion IN ('Retiro', 'Redencion_Certificado')
            ), 0) AS TotalRetiros,
            COALESCE((
                SELECT SUM(dv.Monto)
                FROM Caja.DevolucionesCaja dv
                WHERE dv.IdJornadaCaja = j.IdJornadaCaja AND dv.Estado = 'REGISTRADA'
            ), 0) AS TotalDevolucionesBoveda,
            COALESCE((
                SELECT SUM(dv.Monto)
                FROM Caja.DevolucionesCaja dv
                WHERE dv.IdJornadaCaja = j.IdJornadaCaja
                  AND dv.Estado = 'REGISTRADA'
                  AND dv.IdCuadreCaja IS NOT NULL
            ), 0) AS TotalDevolucionFinal
        FROM Caja.JornadasCaja j
        WHERE j.IdJornadaCaja = :id
        """,
        {"id": id_jornada},
    )


def insertar_cuadre(
    conn: Connection,
    id_jornada: int,
    id_usuario: int,
    totales: Fila,
    id_fecha_contable: int,
    observaciones: str | None,
) -> int:
    fila = conn.execute(
        text(
            """
            SET NOCOUNT ON;

            DECLARE @ids TABLE (Id int);

            INSERT INTO Caja.CuadreCaja (
                IdJornadaCaja,
                IdUsuario,
                FechaHoraCuadre,
                SaldoInicial,
                TotalDotaciones,
                TotalDepositos,
                TotalRetiros,
                TotalPagos,
                TotalDevolucionesBoveda,
                SaldoFinalFisico,
                DiferenciaDinero,
                EstadoCuadre,
                IdAutorizadoPor,
                IdFechaContable,
                Observaciones
            )
            OUTPUT INSERTED.IdCuadreCaja INTO @ids
            VALUES (
                :id_jornada,
                :id_usuario,
                -- Hora de Ecuador como el resto de Caja: en Azure SQL GETDATE() es UTC
                CAST(
                    SYSDATETIMEOFFSET()
                    AT TIME ZONE 'SA Pacific Standard Time'
                    AS datetime2
                ),
                :saldo_inicial,
                :total_dotaciones,
                :total_depositos,
                :total_retiros,
                :total_pagos,
                :total_devoluciones,
                NULL,
                NULL,
                'PENDIENTE',
                NULL,
                :id_fecha_contable,
                :observaciones
            );

            SELECT Id FROM @ids;
            """
        ),
        {
            "id_jornada": id_jornada,
            "id_usuario": id_usuario,
            "saldo_inicial": totales["SaldoInicial"],
            "total_dotaciones": totales["TotalDotaciones"],
            "total_depositos": totales["TotalDepositos"],
            "total_retiros": totales["TotalRetiros"],
            "total_pagos": totales["TotalPagos"],
            "total_devoluciones": totales["TotalDevolucionesBoveda"],
            "id_fecha_contable": id_fecha_contable,
            "observaciones": observaciones,
        },
    ).first()

    if fila is None:
        raise RuntimeError("La BD no devolvió el id del cuadre")

    return int(fila[0])


def obtener_cuadre(conn: Connection, id_cuadre: int) -> Fila | None:
    """Obtiene un cuadre por su identificador."""
    return _fila(
        conn,
        """
        SELECT
            IdCuadreCaja,
            IdJornadaCaja,
            IdUsuario,
            FechaHoraCuadre,
            SaldoInicial,
            TotalDotaciones,
            TotalDepositos,
            TotalRetiros,
            TotalPagos,
            TotalDevolucionesBoveda,
            SaldoFinalFisico,
            DiferenciaDinero,
            EstadoCuadre,
            IdAutorizadoPor,
            IdFechaContable,
            Observaciones
        FROM Caja.CuadreCaja
        WHERE IdCuadreCaja = :id
        """,
        {"id": id_cuadre},
    )


# --- CAJ-16: conteo físico ----------


def registrar_conteo(
    conn: Connection,
    id_cuadre: int,
    totales: Fila,
    saldo_final_fisico: Any,
    diferencia: Any,
    estado: str,
    observaciones: str | None,
) -> bool:
    """Actualiza el conteo físico mientras el cuadre no esté autorizado."""
    resultado = conn.execute(
        text(
            """
            UPDATE Caja.CuadreCaja
            SET SaldoInicial = :saldo_inicial,
                TotalDotaciones = :total_dotaciones,
                TotalDepositos = :total_depositos,
                TotalRetiros = :total_retiros,
                TotalPagos = :total_pagos,
                TotalDevolucionesBoveda = :total_devoluciones,
                SaldoFinalFisico = :fisico,
                DiferenciaDinero = :diferencia,
                EstadoCuadre = :estado,
                Observaciones = COALESCE(:observaciones, Observaciones),
                BorradorConteo = NULL
            WHERE IdCuadreCaja = :id
              AND IdAutorizadoPor IS NULL
            """
        ),
        {
            "id": id_cuadre,
            "saldo_inicial": totales["SaldoInicial"],
            "total_dotaciones": totales["TotalDotaciones"],
            "total_depositos": totales["TotalDepositos"],
            "total_retiros": totales["TotalRetiros"],
            "total_pagos": totales["TotalPagos"],
            "total_devoluciones": totales["TotalDevolucionesBoveda"],
            "fisico": saldo_final_fisico,
            "diferencia": diferencia,
            "estado": estado,
            "observaciones": observaciones,
        },
    )

    return resultado.rowcount == 1


def invalidar_conteo(conn: Connection, id_cuadre: int) -> None:
    """Devuelve el cuadre a PENDIENTE. El llamador tiene bloqueada la jornada."""
    conn.execute(
        text(
            """
            UPDATE Caja.CuadreCaja
            SET SaldoFinalFisico = NULL,
                DiferenciaDinero = NULL,
                EstadoCuadre = 'PENDIENTE',
                IdAutorizadoPor = NULL,
                BorradorConteo = NULL
            WHERE IdCuadreCaja = :id
            """
        ),
        {"id": id_cuadre},
    )


def devolucion_final_pendiente(conn: Connection, jornada: int) -> bool:
    return (
        conn.scalar(
            text("""
            SELECT TOP (1) 1 FROM Caja.SolicitudDevolucion
            WHERE IdJornadaCaja=:jornada AND Resultado IS NULL AND Cancelada=0
              AND JSON_VALUE(Datos, '$.id_cuadre_caja') IS NOT NULL
        """),
            {"jornada": jornada},
        )
        == 1
    )


# --- CAJ-15: devolución a bóveda ----------


def obtener_solicitud_devolucion(
    conn: Connection, jornada: int, clave: str
) -> Fila | None:
    return _fila(
        conn,
        """
        SELECT SolicitadoPor, AutorizadoPor, Clave, Datos, Resultado, Cancelada, Monto
        FROM Caja.SolicitudDevolucion
        WHERE IdJornadaCaja=:jornada AND Clave=:clave
    """,
        {"jornada": jornada, "clave": clave},
    )


def solicitudes_devolucion(conn: Connection, jornada: int, actor: int) -> list[Fila]:
    return _filas(
        conn,
        """
        SELECT SolicitadoPor, AutorizadoPor, Clave, Datos, Resultado, Cancelada, Monto
        FROM Caja.SolicitudDevolucion
        WHERE IdJornadaCaja=:jornada AND Resultado IS NULL AND Cancelada = 0
          AND (SolicitadoPor=:actor OR AutorizadoPor=:actor)
        ORDER BY Clave
    """,
        {"jornada": jornada, "actor": actor},
    )


def insertar_solicitud_devolucion(
    conn: Connection,
    jornada: int,
    clave: str,
    cajero: int,
    custodio: int,
    datos: str,
    monto: Decimal,
) -> None:
    conn.execute(
        text("""
        INSERT Caja.SolicitudDevolucion (IdJornadaCaja, Clave, SolicitadoPor, AutorizadoPor, Datos, Monto)
        VALUES (:jornada, :clave, :cajero, :custodio, :datos, :monto)
    """),
        {
            "jornada": jornada,
            "clave": clave,
            "cajero": cajero,
            "custodio": custodio,
            "datos": datos,
            "monto": monto,
        },
    )


def cancelar_solicitud_devolucion(conn: Connection, jornada: int, clave: str) -> None:
    conn.execute(
        text("""
        UPDATE Caja.SolicitudDevolucion SET Cancelada=1
        WHERE IdJornadaCaja=:jornada AND Clave=:clave AND Resultado IS NULL
    """),
        {"jornada": jornada, "clave": clave},
    )


def completar_solicitud_devolucion(
    conn: Connection, jornada: int, clave: str, resultado: str
) -> None:
    conn.execute(
        text("""
        UPDATE Caja.SolicitudDevolucion SET Resultado=:resultado
        WHERE IdJornadaCaja=:jornada AND Clave=:clave
    """),
        {"jornada": jornada, "clave": clave, "resultado": resultado},
    )


def registrar_devolucion(
    conn: Connection,
    id_jornada: int,
    id_cuadre: int | None,
    id_boveda: int,
    autorizado_por: int,
    desglose_json: str,
    observacion: str | None,
    clave: str | None = None,
    huella: bytes | None = None,
) -> Fila:
    """Ejecuta Caja.usp_RegistrarDevolucionCaja con parámetros de salida."""
    return ejecutar_con_salidas(
        conn,
        """
        SET NOCOUNT ON;

        DECLARE
            @IdDevolucionCaja int,
            @IdMovimientoBoveda bigint,
            @SuperaLimiteMaximo bit, @Repetida bit;

        EXEC Caja.usp_RegistrarDevolucionCaja
            @IdJornadaCaja = ?,
            @IdCuadreCaja = ?,
            @IdBovedaDestino = ?,
            @AutorizadoPor = ?,
            @DesgloseJson = ?,
            @Observacion = ?,
            @IdDevolucionCaja = @IdDevolucionCaja OUTPUT,
            @IdMovimientoBoveda = @IdMovimientoBoveda OUTPUT,
            @SuperaLimiteMaximo = @SuperaLimiteMaximo OUTPUT,
            @Clave = ?, @Huella = ?, @Repetida = @Repetida OUTPUT;

        SELECT
            @IdDevolucionCaja AS IdDevolucionCaja,
            @IdMovimientoBoveda AS IdMovimientoBoveda,
            @SuperaLimiteMaximo AS SuperaLimiteMaximo, @Repetida AS Repetida;
        """,
        (
            id_jornada,
            id_cuadre,
            id_boveda,
            autorizado_por,
            desglose_json,
            observacion,
            clave,
            huella,
        ),
    )


def obtener_devolucion(
    conn: Connection,
    id_devolucion: int,
) -> Fila | None:
    """Consulta una devolución registrada."""
    return _fila(
        conn,
        """
        SELECT
            IdDevolucionCaja,
            IdJornadaCaja,
            IdCuadreCaja,
            IdBovedaDestino,
            Monto,
            IdMovimientoBoveda,
            IdFechaContable,
            IdAsientoContable,
            Estado
        FROM Caja.DevolucionesCaja
        WHERE IdDevolucionCaja = :id
        """,
        {"id": id_devolucion},
    )


def vincular_asiento_devolucion(
    conn: Connection, devolucion: int, asiento: int
) -> None:
    conn.execute(
        text(
            "UPDATE Caja.DevolucionesCaja SET IdAsientoContable = :asiento "
            "WHERE IdDevolucionCaja = :devolucion"
        ),
        {"devolucion": devolucion, "asiento": asiento},
    )


# --- CAJ-17: autorización del cuadre ----------


def autorizar_cuadre(
    conn: Connection,
    id_cuadre: int,
    autorizado_por: int,
    observaciones: str | None,
) -> bool:
    """Autoriza un cuadre que tenga conteo físico y no esté autorizado."""
    resultado = conn.execute(
        text(
            """
            UPDATE Caja.CuadreCaja
            SET IdAutorizadoPor = :autorizado_por,
                Observaciones = COALESCE(:observaciones, Observaciones)
            WHERE IdCuadreCaja = :id
              AND IdAutorizadoPor IS NULL
              AND SaldoFinalFisico IS NOT NULL
            """
        ),
        {
            "id": id_cuadre,
            "autorizado_por": autorizado_por,
            "observaciones": observaciones,
        },
    )
    return resultado.rowcount == 1


# --- CAJ-18: cierre de jornada ----------


def cerrar_jornada(conn: Connection, id_jornada: int) -> bool:
    """Cierra una jornada abierta y registra su fecha de cierre."""
    resultado = conn.execute(
        text(
            """
            UPDATE Caja.JornadasCaja
            SET Estado = 'CERRADA',
                -- Hora de Ecuador como la apertura: en Azure SQL GETDATE() es UTC
                FechaHoraCierre = CAST(
                    SYSDATETIMEOFFSET()
                    AT TIME ZONE 'SA Pacific Standard Time'
                    AS datetime2
                )
            WHERE IdJornadaCaja = :id
              AND Estado = 'ABIERTA'
            """
        ),
        {"id": id_jornada},
    )
    return resultado.rowcount == 1


# --- CAJ-09: depósito en ventanilla ----------


def dotacion_inicial_registrada(conn: Connection, id_jornada: int) -> bool:
    fila = _fila(
        conn,
        """
        SELECT TOP (1) 1 AS Existe
        FROM Caja.DotacionesCaja
        WHERE IdJornadaCaja = :id
          AND TipoDotacion = 'INICIAL'
        """,
        {"id": id_jornada},
    )
    return fila is not None


def valores_denominaciones(
    conn: Connection, ids: list[int], *, solo_activas: bool = False
) -> dict[int, Any]:
    """Obtiene el valor facial de las denominaciones.

    `solo_activas` limita a las de `Estado='A'` (efectivo nuevo de ventanilla); el
    conteo, las devoluciones y los reversos siguen aceptando piezas ya retiradas.
    """
    if not ids:
        return {}

    sentencia = text(
        """
        SELECT IdDenominacion, Valor
        FROM Catalogo.Denominacion
        WHERE IdDenominacion IN :ids AND (:activas = 0 OR Estado = 'A')
        """
    ).bindparams(bindparam("ids", expanding=True))

    return {
        int(fila["IdDenominacion"]): fila["Valor"]
        for fila in conn.execute(
            sentencia, {"ids": ids, "activas": 1 if solo_activas else 0}
        ).mappings()
    }


# --- CAJ-10: series de billetes ----------


def registrar_series(
    conn: Connection,
    id_transaccion: int,
    id_denominacion: int,
    cantidad: int,
    series_json: str,
) -> None:
    """Ejecuta Boveda.usp_RegistrarSeriesBilletes.

    Envía las series como un arreglo JSON de cadenas.
    El formato debe verificarse contra el procedimiento real.
    """
    conn.execute(
        text(
            """
            EXEC Boveda.usp_RegistrarSeriesBilletes
                @IdTransaccion = :id_transaccion,
                @IdDenominacion = :id_denominacion,
                @CantidadDeclarada = :cantidad,
                @SeriesJson = :series
            """
        ),
        {
            "id_transaccion": id_transaccion,
            "id_denominacion": id_denominacion,
            "cantidad": cantidad,
            "series": series_json,
        },
    )
