"""SQL de los avisos. Nada hace commit: la transacción es de quien llama."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from app.core.database.entidad import ENTIDAD_SQL, declarar_recurso
from app.modules.notificaciones.modelos import Aviso, Canal, Intento

# La política de la base ya filtra por entidad; el filtro explícito además usa los índices.
_E = f"IdEntidad = {ENTIDAD_SQL}"

_PREVIO = text(
    f"""
    SELECT IdEnvio, Huella FROM Notificaciones.Envio WITH (UPDLOCK, HOLDLOCK)
    WHERE {_E} AND ClaveIdempotencia = :clave"""  # nosec B608 - constantes del código
)
_INSERTAR = text(
    """
    INSERT Notificaciones.Envio (
        ClaveIdempotencia, Huella, Evento, Categoria, IdCliente, IdUsuario, RelacionDeuda,
        Remitente, Asunto, Texto, VersionPlantilla, ViasMinimas)
    OUTPUT inserted.IdEnvio
    VALUES (:clave, :huella, :evento, :categoria, :cliente, :usuario, :relacion,
            :remitente, :asunto, :texto, :version, :vias)"""
)
_TOMAR = text(
    f"""
    SET NOCOUNT ON;
    DECLARE @tomado TABLE (IdEnvio bigint);
    ;WITH proximo AS (
        SELECT TOP (1) * FROM Notificaciones.Envio WITH (UPDLOCK, READPAST, ROWLOCK)
        WHERE {_E} AND (CAST(:id AS bigint) IS NULL OR IdEnvio = CAST(:id AS bigint))
          AND ((Estado = 'Pendiente' AND ProximoUtc <= SYSUTCDATETIME())
               OR (Estado = 'EnCurso' AND VenceUtc <= SYSUTCDATETIME()))
        ORDER BY ProximoUtc, IdEnvio
    )
    UPDATE proximo SET Estado = 'EnCurso', Token = :token,
        VenceUtc = DATEADD(second, :segundos, SYSUTCDATETIME())
    OUTPUT inserted.IdEnvio INTO @tomado;
    SELECT e.IdEnvio, e.Evento, e.Categoria, e.IdCliente, e.IdUsuario, e.Remitente,
           e.Asunto, e.Texto, e.ViasMinimas, e.Rondas, SYSUTCDATETIME() AS Ahora
    FROM Notificaciones.Envio AS e JOIN @tomado AS t ON t.IdEnvio = e.IdEnvio
    WHERE e.{_E};"""  # nosec B608
)
_PROXIMO = text(
    f"""
    SELECT DATEDIFF_BIG(millisecond, SYSUTCDATETIME(), MIN(ProximoUtc))
    FROM Notificaciones.Envio
    WHERE {_E} AND Estado = 'Pendiente'
      AND (CAST(:id AS bigint) IS NULL OR IdEnvio = CAST(:id AS bigint))"""  # nosec B608
)
# @@ROWCOUNT y no `rowcount`: el NOCOUNT que dejan otros lotes en la conexión da -1
_RENOVAR = text(
    f"""
    SET NOCOUNT ON;
    UPDATE Notificaciones.Envio
    SET VenceUtc = DATEADD(second, :segundos, SYSUTCDATETIME())
    WHERE {_E} AND IdEnvio = :id AND Estado = 'EnCurso' AND Token = :token;
    SELECT @@ROWCOUNT;"""  # nosec B608
)
_SOLTAR = text(
    f"""
    SET NOCOUNT ON;
    UPDATE Notificaciones.Envio
    SET Estado = :estado, MotivoNoEnvio = :motivo, Rondas = Rondas + :ronda,
        ProximoUtc = COALESCE(CAST(:proximo AS datetime2(3)), ProximoUtc), Token = NULL, VenceUtc = NULL,
        FinUtc = CASE WHEN :estado = 'Pendiente' THEN NULL ELSE SYSUTCDATETIME() END
    WHERE {_E} AND IdEnvio = :id AND Estado = 'EnCurso' AND Token = :token;
    SELECT @@ROWCOUNT;"""  # nosec B608
)
_INTENTOS = text(
    f"""
    SELECT Canal, Resultado, FinUtc FROM Notificaciones.Intento
    WHERE {_E} AND IdEnvio = :id ORDER BY IdIntento"""  # nosec B608
)
_CERRAR_HUERFANOS = text(
    f"""
    UPDATE Notificaciones.Intento
    SET Resultado = 'Fallido', Detalle = 'INTERRUMPIDO', FinUtc = SYSUTCDATETIME()
    WHERE {_E} AND IdEnvio = :id AND Resultado = 'EnCurso'"""  # nosec B608
)
_ABRIR_INTENTO = text(
    f"""
    INSERT Notificaciones.Intento (IdEnvio, Canal, Proveedor, Numero, DestinoEnmascarado)
    OUTPUT inserted.IdIntento
    SELECT :id, :canal, :proveedor,
           1 + (SELECT COUNT(*) FROM Notificaciones.Intento
                WHERE {_E} AND IdEnvio = :id AND Canal = :canal),
           :destino"""  # nosec B608
)
_CERRAR_INTENTO = text(
    f"""
    UPDATE Notificaciones.Intento
    SET Resultado = :resultado, Detalle = :detalle, FinUtc = SYSUTCDATETIME()
    WHERE {_E} AND IdIntento = :id AND Resultado = 'EnCurso'"""  # nosec B608
)
_ORDEN = text(
    f"""
    SELECT IdCliente, Evento, Canal FROM Notificaciones.OrdenCanal
    WHERE {_E} AND (IdCliente = :cliente OR IdCliente IS NULL)
      AND (Evento = :evento OR Evento IS NULL)
    ORDER BY Prioridad"""  # nosec B608
)
# Un intento interrumpido pudo llegar: cuenta como contacto del día
_COBRANZA_DEL_DIA = text(
    f"""
    SELECT DISTINCT i.Canal
    FROM Notificaciones.Intento AS i
    JOIN Notificaciones.Envio AS e ON e.IdEntidad = i.IdEntidad AND e.IdEnvio = i.IdEnvio
    WHERE i.{_E} AND e.Categoria = 'COBRANZA' AND e.IdCliente = :cliente AND e.IdEnvio <> :id
      AND i.InicioUtc >= :desde AND i.InicioUtc < :hasta
      AND (i.Resultado IN ('Entregado', 'EnCurso') OR i.Detalle = 'INTERRUMPIDO')"""  # nosec B608
)
_BLOQUEAR_COBRANZA = text(
    declarar_recurso("CONCAT(N'NOT:COBRANZA:', :cliente)")
    + """
    DECLARE @r int;
    EXEC @r = sys.sp_getapplock @Resource = @recurso, @LockMode = 'Exclusive',
        @LockOwner = 'Transaction', @LockTimeout = 5000;
    SELECT @r;"""
)
_CONTACTO_CLIENTE = text(
    f"""
    SELECT Estado, TelefonoCelular, Email,
           CAST(CASE WHEN EmailVerificadoPor IS NULL THEN 0 ELSE 1 END AS bit) AS EmailVerificado
    FROM Clientes.Cliente WHERE {_E} AND IdCliente = :id"""  # nosec B608
)
_CORREO_USUARIO = text(
    "SELECT Email FROM Organizacion.Usuarios WHERE UsuarioID = :id AND Estado = 'Activo'"
)


def insertar(conn: Connection, aviso: Aviso, remitente: str) -> int:
    return int(
        conn.execute(
            _INSERTAR,
            {
                "clave": aviso.clave,
                "huella": aviso.huella,
                "evento": aviso.evento,
                "categoria": aviso.categoria,
                "cliente": aviso.id_cliente,
                "usuario": aviso.id_usuario,
                "relacion": aviso.relacion,
                "remitente": remitente,
                "asunto": aviso.asunto,
                "texto": aviso.texto,
                "version": aviso.version_plantilla,
                "vias": aviso.vias,
            },
        ).scalar_one()
    )


def previo(conn: Connection, clave: str) -> tuple[int, bytes] | None:
    fila = conn.execute(_PREVIO, {"clave": clave}).one_or_none()
    return None if fila is None else (int(fila.IdEnvio), bytes(fila.Huella))


def tomar(
    conn: Connection, token: str, segundos: int, id_envio: int | None = None
) -> dict[str, Any] | None:
    """El envío que toca, con su reserva. Otro proceso no lo toma hasta que venza."""
    fila = (
        conn.execute(_TOMAR, {"token": token, "segundos": segundos, "id": id_envio})
        .mappings()
        .one_or_none()
    )
    return None if fila is None else dict(fila)


def milisegundos_para_el_proximo(
    conn: Connection, id_envio: int | None = None
) -> int | None:
    valor = conn.execute(_PROXIMO, {"id": id_envio}).scalar()
    return None if valor is None else max(int(valor), 0)


def ahora(conn: Connection) -> datetime:
    """El reloj de la base, el mismo con que se guardan los intentos."""
    return conn.execute(text("SELECT SYSUTCDATETIME()")).scalar_one()


def renovar(conn: Connection, id_envio: int, token: str, segundos: int) -> bool:
    return (
        conn.execute(
            _RENOVAR, {"id": id_envio, "token": token, "segundos": segundos}
        ).scalar_one()
        == 1
    )


def soltar(
    conn: Connection,
    id_envio: int,
    token: str,
    *,
    estado: str,
    motivo: str | None = None,
    proximo: datetime | None = None,
    nueva_ronda: bool = False,
) -> bool:
    return (
        conn.execute(
            _SOLTAR,
            {
                "id": id_envio,
                "token": token,
                "estado": estado,
                "motivo": motivo,
                "proximo": proximo,
                "ronda": int(nueva_ronda),
            },
        ).scalar_one()
        == 1
    )


def intentos(conn: Connection, id_envio: int) -> list[Intento]:
    return [
        Intento(f.Canal, f.Resultado, f.FinUtc)
        for f in conn.execute(_INTENTOS, {"id": id_envio})
    ]


def cerrar_huerfanos(conn: Connection, id_envio: int) -> None:
    conn.execute(_CERRAR_HUERFANOS, {"id": id_envio})


def abrir_intento(
    conn: Connection, id_envio: int, canal: Canal, proveedor: str, destino: str
) -> int:
    return int(
        conn.execute(
            _ABRIR_INTENTO,
            {
                "id": id_envio,
                "canal": canal,
                "proveedor": proveedor,
                "destino": destino,
            },
        ).scalar_one()
    )


def cerrar_intento(
    conn: Connection, id_intento: int, entregado: bool, detalle: str | None
) -> None:
    conn.execute(
        _CERRAR_INTENTO,
        {
            "id": id_intento,
            "resultado": "Entregado" if entregado else "Fallido",
            "detalle": detalle,
        },
    )


def orden(conn: Connection, id_cliente: int | None, evento: str) -> list[Canal]:
    """El orden más específico guardado: persona y evento, persona, evento o entidad."""
    filas = conn.execute(_ORDEN, {"cliente": id_cliente, "evento": evento}).all()
    for persona, por_evento in (
        (True, True),
        (True, False),
        (False, True),
        (False, False),
    ):
        canales = [
            f.Canal
            for f in filas
            if (f.IdCliente is not None) == persona
            and (f.Evento is not None) == por_evento
        ]
        if canales:
            return canales
    return []


def cobranza_del_dia(
    conn: Connection, id_envio: int, id_cliente: int, desde: datetime, hasta: datetime
) -> set[Canal]:
    """Canales por los que ya se le cobró hoy al cliente con otro aviso."""
    return set(
        conn.execute(
            _COBRANZA_DEL_DIA,
            {"id": id_envio, "cliente": id_cliente, "desde": desde, "hasta": hasta},
        ).scalars()
    )


def bloquear_cobranza(conn: Connection, id_cliente: int) -> bool:
    return (
        int(conn.execute(_BLOQUEAR_COBRANZA, {"cliente": id_cliente}).scalar_one()) >= 0
    )


def contacto_cliente(conn: Connection, id_cliente: int) -> Mapping[str, Any] | None:
    fila = conn.execute(_CONTACTO_CLIENTE, {"id": id_cliente}).mappings().one_or_none()
    return None if fila is None else {str(k): v for k, v in fila.items()}


def correo_usuario(conn: Connection, id_usuario: int) -> str | None:
    return conn.execute(_CORREO_USUARIO, {"id": id_usuario}).scalar_one_or_none()


# --- Historial ---------------------------------------------------------------------

_FILTRO = f"""
    WHERE e.{_E}
      AND e.CreadoUtc >= :desde AND e.CreadoUtc < :hasta
      AND (CAST(:cliente AS int) IS NULL OR e.IdCliente = CAST(:cliente AS int))
      AND (CAST(:evento AS varchar(40)) IS NULL OR e.Evento = CAST(:evento AS varchar(40)))
      AND (CAST(:estado AS varchar(10)) IS NULL OR e.Estado = CAST(:estado AS varchar(10)))
      AND (CAST(:canal AS varchar(10)) IS NULL OR EXISTS (
            SELECT 1 FROM Notificaciones.Intento AS i
            WHERE i.IdEntidad = e.IdEntidad AND i.IdEnvio = e.IdEnvio
              AND i.Canal = CAST(:canal AS varchar(10))))"""  # nosec B608 - constantes del código
_COLUMNAS = """
    SELECT e.IdEnvio, e.Evento, e.Categoria, e.Estado, e.MotivoNoEnvio, e.IdCliente,
           e.IdUsuario, e.CreadoUtc, e.FinUtc,
           COALESCE(NULLIF(TRIM(cl.RazonSocial), ''),
                    TRIM(CONCAT_WS(' ', cl.Nombres, cl.Apellidos))) AS Cliente"""
_DESDE = """
    FROM Notificaciones.Envio AS e
    LEFT JOIN Clientes.Cliente AS cl
      ON cl.IdEntidad = e.IdEntidad AND cl.IdCliente = e.IdCliente"""
_CONTAR = text("SELECT COUNT(*) FROM Notificaciones.Envio AS e" + _FILTRO)  # nosec B608
_LISTAR = text(
    _COLUMNAS
    + _DESDE
    + _FILTRO
    + """
    ORDER BY e.CreadoUtc DESC, e.IdEnvio DESC
    OFFSET :salto ROWS FETCH NEXT :cantidad ROWS ONLY"""
)
_DETALLE = text(
    _COLUMNAS
    + """, e.Remitente, e.Asunto, e.Texto, e.VersionPlantilla, e.ViasMinimas,
           CASE WHEN e.Estado = 'Pendiente' THEN e.ProximoUtc END AS ProximoUtc"""
    + _DESDE
    + f" WHERE e.{_E} AND e.IdEnvio = :id"  # nosec B608
)
_DETALLE_INTENTOS = text(
    f"""
    SELECT Canal, Proveedor, Numero, DestinoEnmascarado, Resultado, Detalle, InicioUtc, FinUtc
    FROM Notificaciones.Intento
    WHERE {_E} AND IdEnvio = :id ORDER BY IdIntento"""  # nosec B608
)


def listar(
    conn: Connection, filtros: Mapping[str, Any], salto: int, cantidad: int
) -> tuple[Sequence[Mapping[str, Any]], int]:
    total = int(conn.execute(_CONTAR, dict(filtros)).scalar_one())
    filas = (
        conn.execute(_LISTAR, {**filtros, "salto": salto, "cantidad": cantidad})
        .mappings()
        .all()
    )
    return [{str(k): v for k, v in f.items()} for f in filas], total


def detalle(
    conn: Connection, id_envio: int
) -> tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]] | None:
    fila = conn.execute(_DETALLE, {"id": id_envio}).mappings().one_or_none()
    if fila is None:
        return None
    lista = conn.execute(_DETALLE_INTENTOS, {"id": id_envio}).mappings().all()
    return (
        {str(k): v for k, v in fila.items()},
        [{str(k): v for k, v in f.items()} for f in lista],
    )
