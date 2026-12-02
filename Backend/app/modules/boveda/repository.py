"""SQL parametrizado de Bóveda; la transacción pertenece al servicio."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, bindparam, text

Fila = dict[str, Any]
ORDEN_MOVIMIENTOS = {
    "idMovimiento": "IdMovimiento",
    "fechaMovimiento": "FechaMovimiento",
    "tipoMovimiento": "TipoMovimiento",
    "naturaleza": "Naturaleza",
    "monto": "Monto",
}
_BOVEDA = """
SELECT IdBoveda AS id_boveda, CodigoBoveda AS codigo_boveda,
       TipoBoveda AS tipo_boveda, RTRIM(IdAgencia) AS id_agencia,
       IdBovedaSuperior AS id_boveda_superior, LimiteMaximo AS limite_maximo,
       LimiteMinimo AS limite_minimo, SaldoActual AS saldo_actual, Estado AS estado
FROM Boveda.Boveda
"""
_MOVIMIENTO = """
SELECT IdMovimiento AS id_movimiento, IdBoveda AS id_boveda,
       IdBovedaContraparte AS id_boveda_contraparte, TipoMovimiento AS tipo_movimiento,
       Naturaleza AS naturaleza, Monto AS monto, SaldoAnterior AS saldo_anterior,
       SaldoPosterior AS saldo_posterior, AutorizadoPor AS autorizado_por,
       IdUsuarioMovimiento AS id_usuario_movimiento,
       IdMovimientoRelacionado AS id_movimiento_relacionado,
       FechaMovimiento AS fecha_movimiento, Observaciones AS observaciones,
       IdAsientoContable AS id_asiento_contable, IdSolicitudMovimiento AS id_solicitud_movimiento
FROM Boveda.MovimientoBoveda
"""
_ARQUEO = """
SELECT IdArqueoBoveda AS id_arqueo_boveda, IdBoveda AS id_boveda,
       FechaHoraArqueo AS fecha_hora_arqueo, TipoArqueo AS tipo_arqueo,
       IdUsuarioArqueador AS id_usuario_arqueador, IdUsuarioTestigo AS id_usuario_testigo,
       Estado AS estado, IdMovimientoAjuste AS id_movimiento_ajuste,
       Observaciones AS observaciones, SaldoTeorico AS saldo_teorico,
       SaldoFisico AS saldo_fisico, IdMovimientoCorte AS id_movimiento_corte,
       IdUsuarioAprobador AS id_usuario_aprobador, FechaHoraAprobacion AS fecha_hora_aprobacion
FROM Boveda.ArqueoBoveda
"""
_CONTAR_MOVIMIENTOS = "SELECT COUNT_BIG(*) FROM Boveda.MovimientoBoveda"


def _filas(conn: Connection, sql: str, params: Fila) -> list[Fila]:
    return [dict(f) for f in conn.execute(text(sql), params).mappings()]


def _fila(conn: Connection, sql: str, params: Fila) -> Fila | None:
    fila = conn.execute(text(sql), params).mappings().first()
    return dict(fila) if fila is not None else None


def listar_bovedas(
    conn: Connection, agencia: str | None, tipo: str | None
) -> list[Fila]:
    return _filas(
        conn,
        _BOVEDA
        + " WITH (HOLDLOCK)"
        + """
        WHERE Estado <> 'E' AND (:agencia IS NULL OR IdAgencia = :agencia)
          AND (:tipo IS NULL OR TipoBoveda = :tipo) ORDER BY IdBoveda
        """,
        {"agencia": agencia, "tipo": tipo},
    )


def obtener_boveda(
    conn: Connection, id_boveda: int, bloquear: bool = False
) -> Fila | None:
    bloqueo = " WITH (UPDLOCK, HOLDLOCK)" if bloquear else ""
    return _fila(conn, _BOVEDA + bloqueo + " WHERE IdBoveda = :id", {"id": id_boveda})


def generales_de_matriz(conn: Connection) -> list[Fila]:
    return _filas(
        conn,
        """
        SELECT b.IdBoveda AS id_boveda, b.CodigoBoveda AS codigo_boveda,
               b.TipoBoveda AS tipo_boveda, RTRIM(b.IdAgencia) AS id_agencia,
               b.IdBovedaSuperior AS id_boveda_superior, b.LimiteMinimo AS limite_minimo,
               b.LimiteMaximo AS limite_maximo, b.Estado AS estado
        FROM Boveda.Boveda AS b
        JOIN Organizacion.Agencia AS a ON a.IdAgencia = b.IdAgencia
        WHERE b.TipoBoveda = 'General' AND b.Estado = 'A'
            AND a.TipoAgencia = 'Matriz' AND a.Estado IN ('A', 'I')
        ORDER BY b.CodigoBoveda
        """,
        {},
    )


def tiene_subordinadas(conn: Connection, id_boveda: int, eliminar: bool) -> bool:
    return (
        conn.execute(
            text("""
            SELECT TOP (1) 1 FROM Boveda.Boveda
            WHERE IdBovedaSuperior = :id AND (Estado = 'A' OR (:eliminar = 1 AND Estado = 'I'))
        """),
            {"id": id_boveda, "eliminar": eliminar},
        ).first()
        is not None
    )


def tiene_inventario(conn: Connection, id_boveda: int) -> bool:
    return (
        conn.execute(
            text("""
            SELECT TOP (1) 1 FROM Boveda.BovedaDenominacion
            WHERE IdBoveda = :id AND CantidadActual > 0
        """),
            {"id": id_boveda},
        ).first()
        is not None
    )


def tiene_operacion_pendiente(conn: Connection, id_boveda: int) -> bool:
    return bool(
        conn.execute(
            text("""
            SELECT CASE WHEN EXISTS (
                SELECT 1 FROM Boveda.SolicitudMovimientoBoveda
                WHERE (IdBoveda = :id OR IdBovedaContraparte = :id)
                  AND Estado IN ('PENDIENTE', 'APROBADO', 'DESPACHADO')
            ) OR EXISTS (
                SELECT 1 FROM Caja.SolicitudDotacion AS s
                JOIN Caja.JornadasCaja AS j ON j.IdJornadaCaja = s.IdJornada
                WHERE s.IdBoveda = :id AND j.Estado = 'ABIERTA'
                  AND s.Estado IN ('PENDIENTE', 'CONFIRMADA')
            ) OR EXISTS (
                SELECT 1 FROM Boveda.ArqueoBoveda AS a
                LEFT JOIN Boveda.NovedadCajero AS n ON n.IdArqueoBoveda = a.IdArqueoBoveda
                WHERE a.IdBoveda = :id AND (
                    a.Estado = 'REGISTRADO'
                    OR (n.IdNovedad IS NOT NULL AND n.FechaResolucion IS NULL)
                )
            ) THEN 1 ELSE 0 END
        """),
            {"id": id_boveda},
        ).scalar_one()
    )


def actualizar_estado(conn: Connection, id_boveda: int, estado: str) -> None:
    conn.execute(
        text("UPDATE Boveda.Boveda SET Estado = :estado WHERE IdBoveda = :id"),
        {"id": id_boveda, "estado": estado},
    )


def insertar_boveda(conn: Connection, agencia: str, datos: Fila) -> int:
    return conn.execute(
        text("""
            SET NOCOUNT ON;
            DECLARE @nueva TABLE (IdBoveda int);
            INSERT Boveda.Boveda (
                CodigoBoveda, TipoBoveda, IdAgencia, IdBovedaSuperior,
                LimiteMinimo, LimiteMaximo, SaldoActual, Estado
            )
            OUTPUT inserted.IdBoveda INTO @nueva
            VALUES (
                :codigo_boveda, :tipo_boveda, :agencia, :id_boveda_superior,
                :limite_minimo, :limite_maximo, 0, 'A'
            );
            SELECT IdBoveda FROM @nueva;
        """),
        {**datos, "agencia": agencia},
    ).scalar_one()


def inventarios(conn: Connection, ids: list[int]) -> dict[int, list[Fila]]:
    resultado: dict[int, list[Fila]] = {i: [] for i in ids}
    for inicio in range(0, len(ids), 1000):
        consulta = text("""
            SELECT bd.IdBoveda AS id_boveda, bd.IdDenominacion AS id_denominacion,
                   bd.CantidadActual AS cantidad_actual, d.Valor AS valor
            FROM Boveda.BovedaDenominacion bd
            JOIN Catalogo.Denominacion d ON d.IdDenominacion = bd.IdDenominacion
            WHERE bd.IdBoveda IN :ids ORDER BY bd.IdDenominacion
        """).bindparams(bindparam("ids", expanding=True))
        for f in conn.execute(
            consulta, {"ids": ids[inicio : inicio + 1000]}
        ).mappings():
            resultado[f["id_boveda"]].append(dict(f))
    return resultado


def denominaciones(conn: Connection, ids: list[int]) -> dict[int, Fila]:
    consulta = text("""
        SELECT IdDenominacion AS id_denominacion, Valor AS valor, Estado AS estado
        FROM Catalogo.Denominacion WITH (HOLDLOCK) WHERE IdDenominacion IN :ids
    """).bindparams(bindparam("ids", expanding=True))
    return {
        f["id_denominacion"]: dict(f)
        for f in conn.execute(consulta, {"ids": ids}).mappings()
    }


def ultimo_movimiento(conn: Connection, id_boveda: int) -> int:
    return int(
        conn.execute(
            text(
                "SELECT COALESCE(MAX(IdMovimiento), 0) FROM Boveda.MovimientoBoveda WHERE IdBoveda = :id"
            ),
            {"id": id_boveda},
        ).scalar_one()
    )


def obtener_movimiento(conn: Connection, id_movimiento: int) -> Fila:
    fila = _fila(conn, _MOVIMIENTO + " WHERE IdMovimiento = :id", {"id": id_movimiento})
    if fila is None:
        raise RuntimeError("No se encontró el movimiento recién registrado")
    return fila


def desgloses_movimientos(conn: Connection, ids: list[int]) -> dict[int, list[Fila]]:
    resultado: dict[int, list[Fila]] = {i: [] for i in ids}
    if ids:
        consulta = text("""
            SELECT IdMovimiento AS id_movimiento, IdDenominacion AS id_denominacion, Cantidad AS cantidad
            FROM Boveda.MovimientoBovedaDenominacion WHERE IdMovimiento IN :ids ORDER BY IdDenominacion
        """).bindparams(bindparam("ids", expanding=True))
        for f in conn.execute(consulta, {"ids": ids}).mappings():
            resultado[f["id_movimiento"]].append(dict(f))
    return resultado


def listar_movimientos(
    conn: Connection,
    id_boveda: int,
    tipo: str | None,
    desde: date | None,
    hasta: date | None,
    page: int,
    page_size: int,
    sort: str,
) -> tuple[list[Fila], int]:
    campo, direccion = sort.split(",")
    columna = ORDEN_MOVIMIENTOS[campo]
    # Solo estos dos literales pueden llegar al SQL; nunca se interpola texto libre.
    orden = "ASC" if direccion == "asc" else "DESC"
    filtros = """ WHERE IdBoveda = :id AND (:tipo IS NULL OR TipoMovimiento = :tipo)
        AND (:desde IS NULL OR FechaMovimiento >= :desde)
        AND (:hasta IS NULL OR FechaMovimiento < :hasta) """
    params = {
        "id": id_boveda,
        "tipo": tipo,
        "desde": desde,
        "hasta": hasta + timedelta(days=1) if hasta else None,
    }
    total = int(conn.execute(text(_CONTAR_MOVIMIENTOS + filtros), params).scalar_one())
    desempate = "" if campo == "idMovimiento" else ", IdMovimiento DESC"
    filas = _filas(
        conn,
        _MOVIMIENTO
        + filtros
        + f" ORDER BY {columna} {orden}{desempate} OFFSET :offset ROWS FETCH NEXT :size ROWS ONLY",
        {**params, "offset": (page - 1) * page_size, "size": page_size},
    )
    return filas, total


def crear_movimiento(conn: Connection, datos: Fila) -> int:
    return int(
        conn.execute(
            text("""
        INSERT INTO Boveda.MovimientoBoveda
            (IdBoveda, IdBovedaContraparte, TipoMovimiento, Naturaleza, Monto,
             SaldoAnterior, SaldoPosterior, AutorizadoPor, IdUsuarioMovimiento,
             Observaciones, FechaMovimiento, IdMovimientoRelacionado, IdFechaContable,
             IdArqueoBoveda, ClaveIdempotencia, HuellaPeticion)
        OUTPUT INSERTED.IdMovimiento
        VALUES (:id_boveda, :contraparte, :tipo, :naturaleza, :monto,
                :anterior, :posterior, :autorizador, :actor, :observaciones, :ahora,
                :relacionado, :fecha_contable, :arqueo, :clave, :huella)
    """),
            datos,
        ).scalar_one()
    )


def actualizar_inventario(
    conn: Connection,
    id_boveda: int,
    id_movimiento: int,
    desglose: dict[int, int],
    ingreso: bool,
    ahora: datetime,
    saldo: Decimal,
) -> None:
    for id_denominacion, cantidad in sorted(desglose.items()):
        params = {
            "boveda": id_boveda,
            "movimiento": id_movimiento,
            "denominacion": id_denominacion,
            "cantidad": cantidad,
            "delta": cantidad if ingreso else -cantidad,
            "ahora": ahora,
        }
        conn.execute(
            text("""
            INSERT INTO Boveda.MovimientoBovedaDenominacion (IdMovimiento, IdDenominacion, Cantidad)
            VALUES (:movimiento, :denominacion, :cantidad)
        """),
            params,
        )
        # El servicio ya bloqueó la bóveda; también serializa con los SP de Caja.
        conn.execute(
            text("""
            UPDATE Boveda.BovedaDenominacion SET CantidadActual = CantidadActual + :delta,
                   FechaActualizacion = :ahora
            WHERE IdBoveda = :boveda AND IdDenominacion = :denominacion;
            IF @@ROWCOUNT = 0
                INSERT INTO Boveda.BovedaDenominacion (IdBoveda, IdDenominacion, CantidadActual, FechaActualizacion)
                VALUES (:boveda, :denominacion, :delta, :ahora);
        """),
            params,
        )
    conn.execute(
        text("UPDATE Boveda.Boveda SET SaldoActual = :saldo WHERE IdBoveda = :id"),
        {"id": id_boveda, "saldo": saldo},
    )


def vincular_asiento(conn: Connection, movimiento: int, asiento: int) -> None:
    conn.execute(
        text(
            "UPDATE Boveda.MovimientoBoveda SET IdAsientoContable = :asiento WHERE IdMovimiento = :id"
        ),
        {"id": movimiento, "asiento": asiento},
    )


def relacionar_movimiento(conn: Connection, origen: int, destino: int) -> None:
    conn.execute(
        text(
            "UPDATE Boveda.MovimientoBoveda SET IdMovimientoRelacionado = :destino WHERE IdMovimiento = :origen"
        ),
        {"origen": origen, "destino": destino},
    )


def repeticion(conn: Connection, actor: int, clave: str) -> Fila | None:
    return _fila(
        conn,
        _MOVIMIENTO
        + " WITH (UPDLOCK, HOLDLOCK) WHERE IdUsuarioMovimiento = :actor AND ClaveIdempotencia = :clave",
        {"actor": actor, "clave": clave},
    )


def huella_movimiento(conn: Connection, id_movimiento: int) -> str:
    return str(
        conn.execute(
            text(
                "SELECT HuellaPeticion FROM Boveda.MovimientoBoveda WHERE IdMovimiento = :id"
            ),
            {"id": id_movimiento},
        ).scalar_one()
    )


def listar_arqueos(
    conn: Connection,
    id_boveda: int,
    desde: date | None,
    hasta: date | None,
    estado: str | None,
    tipo: str | None,
    page: int,
    page_size: int,
) -> tuple[list[Fila], int]:
    filas = _filas(
        conn,
        """
        WITH Filtrados AS (
            SELECT IdArqueoBoveda AS id_arqueo_boveda, IdBoveda AS id_boveda,
                   FechaHoraArqueo AS fecha_hora_arqueo, TipoArqueo AS tipo_arqueo,
                   IdUsuarioArqueador AS id_usuario_arqueador,
                   IdUsuarioTestigo AS id_usuario_testigo, Estado AS estado,
                   IdMovimientoAjuste AS id_movimiento_ajuste,
                   Observaciones AS observaciones, SaldoTeorico AS saldo_teorico,
                   SaldoFisico AS saldo_fisico, IdUsuarioAprobador AS id_usuario_aprobador,
                   FechaHoraAprobacion AS fecha_hora_aprobacion,
                   ROW_NUMBER() OVER (
                       ORDER BY FechaHoraArqueo DESC, IdArqueoBoveda DESC
                   ) AS numero_fila
            FROM Boveda.ArqueoBoveda
            WHERE IdBoveda = :boveda
              AND (:desde IS NULL OR FechaHoraArqueo >= :desde)
              AND (:hasta IS NULL OR FechaHoraArqueo < :hasta)
              AND (:estado IS NULL OR Estado = :estado)
              AND (:tipo IS NULL OR TipoArqueo = :tipo)
        )
        SELECT p.*, t.total
        FROM (SELECT COUNT_BIG(*) AS total FROM Filtrados) AS t
        LEFT JOIN Filtrados AS p ON p.numero_fila > :offset AND p.numero_fila <= :limite
        ORDER BY p.numero_fila
        """,
        {
            "boveda": id_boveda,
            "desde": desde,
            "hasta": hasta + timedelta(days=1) if hasta else None,
            "estado": estado,
            "tipo": tipo,
            "offset": (page - 1) * page_size,
            "limite": page * page_size,
        },
    )
    total = int(filas[0]["total"]) if filas else 0
    return [f for f in filas if f["id_arqueo_boveda"] is not None], total


def ajustes_arqueos(conn: Connection, ids: list[int]) -> dict[int, list[int]]:
    resultado: dict[int, list[int]] = {i: [] for i in ids}
    if not ids:
        return resultado
    consulta = text("""
        SELECT IdArqueoBoveda AS id_arqueo_boveda, IdMovimiento AS id_movimiento
        FROM Boveda.MovimientoBoveda WHERE IdArqueoBoveda IN :ids
        ORDER BY IdMovimiento
    """).bindparams(bindparam("ids", expanding=True))
    for fila in conn.execute(consulta, {"ids": ids}).mappings():
        resultado[fila["id_arqueo_boveda"]].append(fila["id_movimiento"])
    return resultado


def obtener_arqueo(
    conn: Connection, id_arqueo: int, bloquear: bool = False
) -> Fila | None:
    bloqueo = " WITH (UPDLOCK, HOLDLOCK)" if bloquear else ""
    return _fila(
        conn, _ARQUEO + bloqueo + " WHERE IdArqueoBoveda = :id", {"id": id_arqueo}
    )


def detalle_arqueo(conn: Connection, id_arqueo: int) -> list[Fila]:
    return _filas(
        conn,
        """
        SELECT IdDenominacion AS id_denominacion, Cantidad AS cantidad,
               CantidadEsperada AS cantidad_esperada, ValorUnitario AS valor
        FROM Boveda.ArqueoBovedaDenominacion WHERE IdArqueoBoveda = :id ORDER BY IdDenominacion
    """,
        {"id": id_arqueo},
    )


def ajustes_arqueo(conn: Connection, id_arqueo: int) -> list[int]:
    return list(
        conn.execute(
            text(
                "SELECT IdMovimiento FROM Boveda.MovimientoBoveda WHERE IdArqueoBoveda = :id ORDER BY IdMovimiento"
            ),
            {"id": id_arqueo},
        ).scalars()
    )


def crear_arqueo(conn: Connection, datos: Fila, detalle: list[Fila]) -> int:
    id_arqueo = int(
        conn.execute(
            text("""
        INSERT INTO Boveda.ArqueoBoveda (IdBoveda, FechaHoraArqueo, TipoArqueo,
            IdUsuarioArqueador, Estado, Observaciones,
            SaldoTeorico, SaldoFisico, IdMovimientoCorte)
        OUTPUT INSERTED.IdArqueoBoveda
        VALUES (:id_boveda, :ahora, :tipo, :actor, :estado,
                :observaciones, :teorico, :fisico, :corte)
    """),
            datos,
        ).scalar_one()
    )
    for f in detalle:
        conn.execute(
            text("""
            INSERT INTO Boveda.ArqueoBovedaDenominacion
                (IdArqueoBoveda, IdDenominacion, Cantidad, CantidadEsperada, ValorUnitario)
            VALUES (:arqueo, :id_denominacion, :cantidad, :cantidad_esperada, :valor)
        """),
            {**f, "arqueo": id_arqueo},
        )
    return id_arqueo


def aprobar_arqueo(
    conn: Connection, id_arqueo: int, actor: int, ahora: datetime, ajuste: int | None
) -> None:
    conn.execute(
        text("""
        UPDATE Boveda.ArqueoBoveda SET Estado = 'APROBADO', IdUsuarioAprobador = :actor,
            FechaHoraAprobacion = :ahora, IdMovimientoAjuste = :ajuste
        WHERE IdArqueoBoveda = :id AND Estado = 'REGISTRADO'
    """),
        {"id": id_arqueo, "actor": actor, "ahora": ahora, "ajuste": ajuste},
    )


def vincular_ajuste_arqueo(conn: Connection, id_arqueo: int, ajuste: int) -> None:
    conn.execute(
        text("""
        UPDATE Boveda.ArqueoBoveda SET IdMovimientoAjuste = :ajuste
        WHERE IdArqueoBoveda = :id
        """),
        {"id": id_arqueo, "ajuste": ajuste},
    )


def novedades_arqueos(
    conn: Connection, ids: list[int], ahora: datetime
) -> dict[int, Fila]:
    if not ids:
        return {}
    consulta = text("""
        SELECT IdArqueoBoveda AS id_arqueo, IdNovedad AS id_novedad,
               IdUsuarioResponsable AS id_usuario_responsable, Monto AS monto,
               FechaVencimiento AS fecha_vencimiento, IdAsientoContable AS id_asiento_contable,
               CASE WHEN FechaResolucion IS NOT NULL THEN 'RESUELTA'
                    WHEN FechaVencimiento <= :ahora THEN 'VENCIDA'
                    ELSE 'PENDIENTE' END AS estado,
               TipoResolucion AS tipo_resolucion, FechaResolucion AS fecha_resolucion,
               IdUsuarioResolucion AS id_usuario_resolucion,
               ReferenciaResolucion AS referencia_resolucion,
               ObservacionesResolucion AS observaciones_resolucion,
               IdAsientoResolucion AS id_asiento_resolucion,
               IdMovimientoReposicion AS id_movimiento_reposicion
        FROM Boveda.NovedadCajero WHERE IdArqueoBoveda IN :ids
        """).bindparams(bindparam("ids", expanding=True))
    return {
        fila["id_arqueo"]: dict(fila)
        for fila in conn.execute(consulta, {"ids": ids, "ahora": ahora}).mappings()
    }


def crear_novedad(conn: Connection, datos: Fila) -> None:
    conn.execute(
        text("""
        INSERT INTO Boveda.NovedadCajero (IdArqueoBoveda, IdUsuarioResponsable, Monto,
             FechaVencimiento, IdAsientoContable)
        VALUES (:arqueo, :responsable, :monto, :vence, :asiento)
        """),
        datos,
    )


def resolver_novedad(conn: Connection, datos: Fila) -> None:
    conn.execute(
        text("""
        UPDATE Boveda.NovedadCajero
        SET TipoResolucion = :tipo, FechaResolucion = :ahora, IdUsuarioResolucion = :actor,
            ReferenciaResolucion = :referencia, ObservacionesResolucion = :observaciones,
            IdAsientoResolucion = :asiento, IdMovimientoReposicion = :movimiento
        WHERE IdNovedad = :id AND FechaResolucion IS NULL
        """),
        datos,
    )
