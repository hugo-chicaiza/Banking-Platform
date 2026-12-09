"""SQL parametrizado de terminales y gavetas (E10-02). La transacción es del servicio.

FechaUltimoMantenimiento es datetime2 y el contrato expone una fecha: se convierte al leer,
porque una hora distinta de medianoche (cargada fuera de la API) no se valida como fecha.
"""

from datetime import date
from typing import Any

from sqlalchemy import Connection, text

Fila = dict[str, Any]

_TERMINAL = """
SELECT a.IdATM AS id_atm, RTRIM(a.CodigoATM) AS codigo_atm,
       RTRIM(a.CodigoAdquirente) AS codigo_adquirente,
       a.TipoTerminal AS tipo_terminal, a.IdCanal AS id_canal,
       RTRIM(a.IdAgencia) AS id_agencia, a.Ubicacion AS ubicacion,
       a.NumeroSerieATM AS numero_serie_atm, a.Estado AS estado,
       a.FechaInstalacion AS fecha_instalacion,
       CAST(a.FechaUltimoMantenimiento AS date) AS fecha_ultimo_mantenimiento
FROM ATM.ATM a
"""
_ORDEN = {
    "idATM": "a.IdATM",
    "codigoATM": "a.CodigoATM",
    "estado": "a.Estado",
    "fechaInstalacion": "a.FechaInstalacion",
}


def listar(
    conn: Connection,
    agencias: tuple[str, ...] | None,
    id_agencia: str | None,
    estado: str | None,
    page: int,
    page_size: int,
    sort: str,
) -> tuple[list[Fila], int]:
    """`agencias` None = sin restricción de agencia (administración global)."""
    campo, _, sentido = sort.partition(",")
    columna = _ORDEN.get(campo, "a.IdATM")
    direccion = "DESC" if sentido.lower() == "desc" else "ASC"
    # IdATM desempata para que la paginación sea estable; si ya es el criterio, no se
    # repite (SQL Server rechaza una columna dos veces en el ORDER BY: error 169).
    orden = f"{columna} {direccion}" + ("" if columna == "a.IdATM" else ", a.IdATM")
    filtros = """
        WHERE (:agencia IS NULL OR RTRIM(a.IdAgencia) = :agencia)
          AND (:estado IS NULL OR a.Estado = :estado)
    """
    parametros: dict[str, Any] = {"agencia": id_agencia, "estado": estado}
    if agencias is not None:
        if not agencias:
            return [], 0
        marcas = ", ".join(f":ag{i}" for i in range(len(agencias)))
        filtros += f" AND RTRIM(a.IdAgencia) IN ({marcas})"
        parametros.update({f"ag{i}": ag for i, ag in enumerate(agencias)})
    total = conn.execute(
        text(f"SELECT COUNT(*) FROM ATM.ATM a {filtros}"),  # nosec B608
        parametros,
    ).scalar_one()
    filas = conn.execute(
        text(
            f"{_TERMINAL} {filtros} ORDER BY {orden} "
            "OFFSET :desde ROWS FETCH NEXT :limite ROWS ONLY"
        ),
        {**parametros, "desde": (page - 1) * page_size, "limite": page_size},
    ).mappings()
    return [dict(f) for f in filas], int(total)


def obtener(conn: Connection, id_atm: int, *, bloquear: bool = False) -> Fila | None:
    pista = " WITH (UPDLOCK, HOLDLOCK)" if bloquear else ""
    fila = (
        conn.execute(
            text(
                _TERMINAL.replace("FROM ATM.ATM a", f"FROM ATM.ATM a{pista}")
                + " WHERE a.IdATM = :id"
            ),
            {"id": id_atm},
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila else None


def codigo_existe(conn: Connection, codigo: str) -> bool:
    return (
        conn.execute(
            text("SELECT 1 FROM ATM.ATM WITH (UPDLOCK, HOLDLOCK) WHERE CodigoATM = :c"),
            {"c": codigo},
        ).first()
        is not None
    )


def canal(conn: Connection, id_canal: int) -> Fila | None:
    fila = (
        conn.execute(
            text(
                "SELECT IdCanal AS id_canal, RequiereTerminal AS requiere_terminal, "
                "Estado AS estado FROM Canal.Canal WHERE IdCanal = :id"
            ),
            {"id": id_canal},
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila else None


def agencia_activa(conn: Connection, id_agencia: str) -> bool:
    fila = conn.execute(
        text("SELECT Estado FROM Organizacion.Agencia WHERE IdAgencia = :a"),
        {"a": id_agencia},
    ).first()
    return fila is not None and str(fila[0]).strip() == "A"


def insertar(conn: Connection, datos: dict[str, Any]) -> int:
    return int(
        conn.execute(
            text("""
                SET NOCOUNT ON;
                DECLARE @ids TABLE (Id int);
                INSERT INTO ATM.ATM (CodigoATM, CodigoAdquirente, TipoTerminal,
                    IdCanal, IdAgencia, Ubicacion, NumeroSerieATM, FechaInstalacion,
                    Estado)
                OUTPUT INSERTED.IdATM INTO @ids
                VALUES (:codigo_atm, :codigo_adquirente, :tipo_terminal, :id_canal,
                    :id_agencia, :ubicacion, :numero_serie_atm, :fecha_instalacion,
                    'A');
                SELECT Id FROM @ids;
            """),
            datos,
        ).scalar_one()
    )


def actualizar_datos(conn: Connection, id_atm: int, campos: dict[str, Any]) -> None:
    columnas = {
        "ubicacion": "Ubicacion",
        "numero_serie_atm": "NumeroSerieATM",
        "codigo_adquirente": "CodigoAdquirente",
    }
    asignaciones = ", ".join(f"{columnas[k]} = :{k}" for k in campos if k in columnas)
    if not asignaciones:
        return
    conn.execute(
        text(f"UPDATE ATM.ATM SET {asignaciones} WHERE IdATM = :id"),  # nosec B608
        {**campos, "id": id_atm},
    )


def cambiar_estado(
    conn: Connection,
    id_atm: int,
    estado: str,
    mantenimiento: date | None,
) -> None:
    conn.execute(
        text("""
            UPDATE ATM.ATM
            SET Estado = :estado,
                FechaUltimoMantenimiento = COALESCE(:mantenimiento, FechaUltimoMantenimiento)
            WHERE IdATM = :id
        """),
        {
            "estado": estado,
            "mantenimiento": mantenimiento,
            "id": id_atm,
        },
    )


def efectivo_en_gavetas(conn: Connection, id_atm: int) -> int:
    """Piezas totales en las gavetas del terminal (bloquea las filas de la lectura)."""
    return int(
        conn.execute(
            text(
                "SELECT COALESCE(SUM(CantidadActual), 0) "
                "FROM ATM.Gaveta WITH (UPDLOCK, HOLDLOCK) WHERE IdATM = :id"
            ),
            {"id": id_atm},
        ).scalar_one()
    )


def gavetas(conn: Connection, id_atm: int, *, bloquear: bool = False) -> list[Fila]:
    pista = " WITH (UPDLOCK, HOLDLOCK)" if bloquear else ""
    filas = conn.execute(
        text(
            "SELECT g.IdGaveta AS id_gaveta, g.NumeroGaveta AS numero_gaveta, "
            "g.IdDenominacion AS id_denominacion, d.Valor AS valor, "
            "g.Capacidad AS capacidad, g.CantidadActual AS cantidad_actual, "
            f"g.Estado AS estado FROM ATM.Gaveta g{pista} "  # nosec B608
            "JOIN Catalogo.Denominacion d ON d.IdDenominacion = g.IdDenominacion "
            "WHERE g.IdATM = :id ORDER BY g.NumeroGaveta"
        ),
        {"id": id_atm},
    ).mappings()
    return [dict(f) for f in filas]


def denominacion(conn: Connection, id_denominacion: int) -> Fila | None:
    fila = (
        conn.execute(
            text(
                "SELECT IdDenominacion AS id_denominacion, Valor AS valor, "
                "TipoPieza AS tipo_pieza, Estado AS estado "
                "FROM Catalogo.Denominacion WHERE IdDenominacion = :id"
            ),
            {"id": id_denominacion},
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila else None


def gaveta(conn: Connection, id_atm: int, numero: int) -> Fila | None:
    fila = (
        conn.execute(
            text("""
                SELECT IdGaveta AS id_gaveta, IdDenominacion AS id_denominacion,
                       Capacidad AS capacidad, CantidadActual AS cantidad_actual,
                       Estado AS estado
                FROM ATM.Gaveta WITH (UPDLOCK, HOLDLOCK)
                WHERE IdATM = :atm AND NumeroGaveta = :n
            """),
            {"atm": id_atm, "n": numero},
        )
        .mappings()
        .one_or_none()
    )
    return dict(fila) if fila else None


def insertar_gaveta(
    conn: Connection, id_atm: int, numero: int, config: dict[str, Any]
) -> None:
    conn.execute(
        text("""
            INSERT INTO ATM.Gaveta (IdATM, NumeroGaveta, IdDenominacion, Capacidad,
                CantidadActual, Estado)
            VALUES (:atm, :n, :denominacion, :capacidad, 0, :estado)
        """),
        {"atm": id_atm, "n": numero, **config},
    )


def actualizar_gaveta(conn: Connection, id_gaveta: int, config: dict[str, Any]) -> None:
    conn.execute(
        text("""
            UPDATE ATM.Gaveta
            SET IdDenominacion = :denominacion, Capacidad = :capacidad, Estado = :estado
            WHERE IdGaveta = :id
        """),
        {"id": id_gaveta, **config},
    )
