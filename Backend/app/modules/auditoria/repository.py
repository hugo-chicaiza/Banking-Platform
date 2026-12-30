"""Consultas de la bitácora de auditoría (SeguridadDB, E8-01).

Solo consultas fijas: los filtros opcionales van como `(:x IS NULL OR ...)` y el alcance
de agencia como lista enlazada (`:todas = 1 OR a.IdAgencia IN :agencias`), nunca texto
concatenado. Lee la vista activa + archivo (E8-02). Las filas del formato anterior no tienen FechaHoraUTC: se filtran por
FechaHora (hora local).
"""

from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import (
    Connection,
    Select,
    bindparam,
    column,
    func,
    literal_column,
    or_,
    select,
    table,
    text,
)

from app.modules.auditoria import tipos_objetivo

# Ecuador: UTC-5 todo el año
_DESFASE_UTC = timedelta(hours=5)

_COLUMNAS = """
    a.AuditoriaID, a.IdEvento, COALESCE(a.CodigoEvento, a.NombreAccion) AS CodigoEvento,
    t.Modulo, t.Severidad, a.FechaHoraUTC, a.FechaHora, a.UsuarioID,
    u.Nombres + ' ' + u.Apellidos AS NombreUsuario, a.IdAgencia, a.Canal, a.DireccionIP,
    a.Resultado, COALESCE(a.TipoObjetivo, a.TablaAfectada) AS TipoObjetivo,
    COALESCE(a.IdObjetivo, a.IDRegistro) AS IdObjetivo, a.IdCorrelacion, a.Descripcion,
    a.FormatoAnterior"""
_ORIGEN = """
    FROM Auditoria.vw_Bitacora AS a
    LEFT JOIN Auditoria.TipoEvento AS t ON t.CodigoEvento = COALESCE(a.CodigoEvento, a.NombreAccion)
    LEFT JOIN Organizacion.Usuarios AS u ON u.UsuarioID = a.UsuarioID"""
_ALCANCE = "(:todas = 1 OR a.IdAgencia IN :agencias)"
_BUSQUEDA = (
    _ORIGEN
    + """
    LEFT JOIN Auditoria.vw_EventoDetalle AS ed ON ed.AuditoriaID = a.AuditoriaID
    WHERE ((a.FechaHoraUTC >= :utc_desde AND a.FechaHoraUTC < :utc_hasta)
           OR (a.FechaHoraUTC IS NULL AND a.FechaHora >= :local_desde AND a.FechaHora < :local_hasta))
      AND (:usuario IS NULL OR a.UsuarioID = :usuario)
      AND (:agencia IS NULL OR a.IdAgencia = :agencia)
      AND (:modulo IS NULL OR t.Modulo = :modulo)
      AND (:codigo_evento IS NULL OR COALESCE(a.CodigoEvento, a.NombreAccion) = :codigo_evento)
      AND (:resultado IS NULL OR a.Resultado = :resultado)
      AND (:tipo_modo = 0
           OR (:tipo_modo = 1 AND COALESCE(a.TipoObjetivo, a.TablaAfectada) IN :tipos)
           OR (:tipo_modo = 2 AND COALESCE(a.TipoObjetivo, a.TablaAfectada) NOT IN :tipos))
      AND (:id_objetivo IS NULL OR COALESCE(a.IdObjetivo, a.IDRegistro) = :id_objetivo)
      AND (:origen IS NULL OR a.DireccionIP = :origen)
      AND (:canal IS NULL OR a.Canal = :canal)
      AND (:correlacion IS NULL OR a.IdCorrelacion = :correlacion)
      AND (:id_solicitud IS NULL
           OR JSON_VALUE(ed.Contenido, '$.idSolicitud') = :id_solicitud
           OR (COALESCE(a.TipoObjetivo, a.TablaAfectada) = 'Seguridad.SolicitudAprobacion'
               AND COALESCE(a.IdObjetivo, a.IDRegistro) = :id_solicitud))
      AND """
    + _ALCANCE
)
_OBJETIVO = (
    _ORIGEN
    + """
    WHERE ((a.TipoObjetivo = :tipo AND a.IdObjetivo = :id_objetivo)
           OR (a.TipoObjetivo IS NULL AND a.TablaAfectada = :tipo AND a.IDRegistro = :id_objetivo))
      AND """
    + _ALCANCE
)
_PAGINA = """
    ORDER BY COALESCE(a.FechaHoraUTC, DATEADD(hour, 5, a.FechaHora)) DESC, a.AuditoriaID DESC
    OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY"""

# Valores para las listas de filtros: mismo rango y alcance que la búsqueda
MAX_OPCIONES = 200
_EN_RANGO = (
    """
    FROM Auditoria.vw_Bitacora AS a
    LEFT JOIN Auditoria.TipoEvento AS t ON t.CodigoEvento = COALESCE(a.CodigoEvento, a.NombreAccion)
    WHERE ((a.FechaHoraUTC >= :utc_desde AND a.FechaHoraUTC < :utc_hasta)
           OR (a.FechaHoraUTC IS NULL AND a.FechaHora >= :local_desde AND a.FechaHora < :local_hasta))
      AND """
    + _ALCANCE
)
_TIPO = "COALESCE(a.TipoObjetivo, a.TablaAfectada)"
_ID = "COALESCE(a.IdObjetivo, a.IDRegistro)"


_CODIGO = "COALESCE(a.CodigoEvento, a.NombreAccion)"
# Cada lista se limita por las que tiene encima: módulo → tipo de evento → tipo de objetivo
_POR_MODULO = "(:modulo IS NULL OR t.Modulo = :modulo)"
_POR_EVENTO = f"(:codigo_evento IS NULL OR {_CODIGO} = :codigo_evento)"
_POR_TIPO = (
    f"(:tipo_modo = 0 OR (:tipo_modo = 1 AND {_TIPO} IN :tipos)"
    f" OR (:tipo_modo = 2 AND {_TIPO} NOT IN :tipos))"
)


def _distintos(columna: str, condicion: str = "1 = 1") -> str:
    return (
        f"SELECT DISTINCT {columna} AS valor"
        + _EN_RANGO
        + f" AND {columna} IS NOT NULL AND {condicion} ORDER BY valor"
    )


def _recientes(columna: str, condicion: str) -> str:
    return (
        f"SELECT TOP ({MAX_OPCIONES}) {columna} AS valor"
        + _EN_RANGO
        + f" AND {columna} IS NOT NULL AND {condicion}"
        + f" GROUP BY {columna} ORDER BY MAX(a.AuditoriaID) DESC"
    )


_AGENCIAS = bindparam("agencias", expanding=True)
_TIPOS_FILTRO = bindparam("tipos", expanding=True)
_OPCIONES = {
    clave: text(sql).bindparams(_AGENCIAS, *extra)
    for clave, sql, extra in (
        ("modulos", _distintos("t.Modulo"), ()),
        ("codigos_evento", _distintos(_CODIGO, _POR_MODULO), ()),
        (
            "tipos_objetivo",
            _distintos(_TIPO, f"{_POR_MODULO} AND {_POR_EVENTO}"),
            (),
        ),
        (
            "canales",
            _distintos("a.Canal", f"{_POR_MODULO} AND {_POR_EVENTO} AND {_POR_TIPO}"),
            (_TIPOS_FILTRO,),
        ),
        (
            "ids_objetivo",
            _recientes(_ID, f"{_POR_MODULO} AND {_POR_EVENTO} AND {_POR_TIPO}"),
            (_TIPOS_FILTRO,),
        ),
        (
            "correlaciones",
            _recientes(
                "a.IdCorrelacion",
                f"{_POR_MODULO} AND {_POR_EVENTO} AND {_POR_TIPO}"
                f" AND (:id_objetivo IS NULL OR {_ID} = :id_objetivo)",
            ),
            (_TIPOS_FILTRO,),
        ),
    )
}
_CONTAR_BUSQUEDA = text("SELECT COUNT(*)" + _BUSQUEDA).bindparams(
    _AGENCIAS, _TIPOS_FILTRO
)
_PAGINA_BUSQUEDA = text("SELECT" + _COLUMNAS + _BUSQUEDA + _PAGINA).bindparams(
    _AGENCIAS, _TIPOS_FILTRO
)
_CONTAR_OBJETIVO = text("SELECT COUNT(*)" + _OBJETIVO).bindparams(_AGENCIAS)
_PAGINA_OBJETIVO = text("SELECT" + _COLUMNAS + _OBJETIVO + _PAGINA).bindparams(
    _AGENCIAS
)
_EVENTO = text(
    "SELECT" + _COLUMNAS + ", a.Cambios" + _ORIGEN + " WHERE a.AuditoriaID = :id"
)
_RELACIONADOS = text(
    "SELECT TOP (200)"
    + _COLUMNAS
    + _ORIGEN
    + " WHERE a.IdCorrelacion = :correlacion AND a.AuditoriaID <> :id AND "
    + _ALCANCE
    + " ORDER BY COALESCE(a.FechaHoraUTC, DATEADD(hour, 5, a.FechaHora)), a.AuditoriaID"
).bindparams(_AGENCIAS)
_APROBACION = text("""
    SELECT s.IdSolicitud, s.CodigoTransaccion, s.Estado, s.NombreSolicitante,
           s.IdInternoSolicitante, s.FechaSolicitud, s.NombreResolutor,
           s.IdInternoResolutor, s.FechaResolucion
    FROM Seguridad.SolicitudAprobacion AS s
    WHERE s.IdSolicitud = TRY_CONVERT(bigint, COALESCE(
        (SELECT JSON_VALUE(ed.Contenido, '$.idSolicitud') FROM Auditoria.vw_EventoDetalle AS ed
         WHERE ed.AuditoriaID = :id),
        (SELECT a.IdObjetivo FROM Auditoria.vw_Bitacora AS a
         WHERE a.AuditoriaID = :id AND a.TipoObjetivo = 'Seguridad.SolicitudAprobacion')))""")
_TIPOS = text(
    "SELECT CodigoEvento, Modulo, Severidad FROM Auditoria.TipoEvento "
    "WHERE Estado = 'A' ORDER BY Modulo, CodigoEvento"
)


def _alcance(agencias: tuple[str, ...] | None) -> dict[str, Any]:
    """None = todas las agencias. Una lista vacía no ve ninguna fila con agencia."""
    return {"todas": int(agencias is None), "agencias": list(agencias or ("",))}


def _tipo(clave: str | None) -> dict[str, Any]:
    modo, nombres = tipos_objetivo.expandir(clave)
    return {"tipo_modo": modo, "tipos": nombres}


def _rango(desde: date, hasta: date) -> dict[str, datetime]:
    """Días de la institución [desde, hasta] en UTC y en hora local (formato anterior)."""
    inicio = datetime.combine(desde, time())
    fin = datetime.combine(hasta + timedelta(days=1), time())
    return {
        "utc_desde": inicio + _DESFASE_UTC,
        "utc_hasta": fin + _DESFASE_UTC,
        "local_desde": inicio,
        "local_hasta": fin,
    }


def buscar_eventos(
    conn: Connection,
    filtros: dict[str, Any],
    agencias: tuple[str, ...] | None,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """`filtros` trae desde y hasta (obligatorios) y los demás filtros opcionales."""
    params: dict[str, Any] = {
        clave: filtros.get(clave)
        for clave in (
            "usuario",
            "agencia",
            "modulo",
            "codigo_evento",
            "resultado",
            "id_objetivo",
            "origen",
            "canal",
            "correlacion",
        )
    }
    solicitud = filtros.get("id_solicitud")
    params["id_solicitud"] = None if solicitud is None else str(solicitud)
    params |= _rango(filtros["desde"], filtros["hasta"]) | _alcance(agencias)
    params |= _tipo(filtros.get("tipo_objetivo"))
    total = conn.execute(_CONTAR_BUSQUEDA, params).scalar_one()
    params |= {"offset": (page - 1) * page_size, "page_size": page_size}
    filas = conn.execute(_PAGINA_BUSQUEDA, params).mappings().all()
    return [dict(f) for f in filas], int(total)


def _consulta_corte() -> Select[Any]:
    """Misma proyección y orden que la búsqueda. El corte limita las filas por clave."""
    a = table(
        "vw_Bitacora",
        *(
            column(nombre)
            for nombre in (
                "AuditoriaID",
                "IdEvento",
                "CodigoEvento",
                "NombreAccion",
                "FechaHoraUTC",
                "FechaHora",
                "UsuarioID",
                "IdAgencia",
                "Canal",
                "DireccionIP",
                "Resultado",
                "TipoObjetivo",
                "TablaAfectada",
                "IdObjetivo",
                "IDRegistro",
                "IdCorrelacion",
                "Descripcion",
                "FormatoAnterior",
            )
        ),
        schema="Auditoria",
    ).alias("a")
    t = table(
        "TipoEvento",
        column("CodigoEvento"),
        column("Modulo"),
        column("Severidad"),
        schema="Auditoria",
    ).alias("t")
    u = table(
        "Usuarios",
        column("UsuarioID"),
        column("Nombres"),
        column("Apellidos"),
        schema="Organizacion",
    ).alias("u")
    codigo = func.coalesce(a.c.CodigoEvento, a.c.NombreAccion)
    fecha = func.coalesce(
        a.c.FechaHoraUTC, func.dateadd(literal_column("hour"), 5, a.c.FechaHora)
    )
    return (
        select(
            a.c.AuditoriaID,
            a.c.IdEvento,
            codigo.label("CodigoEvento"),
            t.c.Modulo,
            t.c.Severidad,
            a.c.FechaHoraUTC,
            a.c.FechaHora,
            a.c.UsuarioID,
            (u.c.Nombres + " " + u.c.Apellidos).label("NombreUsuario"),
            a.c.IdAgencia,
            a.c.Canal,
            a.c.DireccionIP,
            a.c.Resultado,
            func.coalesce(a.c.TipoObjetivo, a.c.TablaAfectada).label("TipoObjetivo"),
            func.coalesce(a.c.IdObjetivo, a.c.IDRegistro).label("IdObjetivo"),
            a.c.IdCorrelacion,
            a.c.Descripcion,
            a.c.FormatoAnterior,
        )
        .select_from(
            a.outerjoin(t, t.c.CodigoEvento == codigo).outerjoin(
                u, u.c.UsuarioID == a.c.UsuarioID
            )
        )
        .where(
            a.c.AuditoriaID.in_(bindparam("ids", expanding=True)),
            or_(bindparam("todas") == 1, a.c.IdAgencia.in_(_AGENCIAS)),
        )
        .order_by(fecha.desc(), a.c.AuditoriaID.desc())
    )


_CORTE = _consulta_corte()


def eventos_corte(
    conn: Connection, ids: list[int], agencias: tuple[str, ...] | None
) -> list[dict[str, Any]]:
    """La misma vista con RLS, alcance y orden de la búsqueda, sin ampliar el conjunto."""
    if not ids:
        return []
    filas = conn.execute(_CORTE, {**_alcance(agencias), "ids": ids}).mappings()
    return [dict(f) for f in filas]


def opciones_filtros(
    conn: Connection,
    filtros: dict[str, Any],
    agencias: tuple[str, ...] | None,
) -> dict[str, list[Any]]:
    """Listas encadenadas. Los tipos de objetivo salen como (clave, etiqueta): el nombre
    técnico no sale de aquí."""
    params: dict[str, Any] = {
        "modulo": filtros.get("modulo"),
        "codigo_evento": filtros.get("codigo_evento"),
        "id_objetivo": filtros.get("id_objetivo"),
    }
    params |= _rango(filtros["desde"], filtros["hasta"]) | _alcance(agencias)
    params |= _tipo(filtros.get("tipo_objetivo"))
    opciones: dict[str, list[Any]] = {}
    for clave, consulta in _OPCIONES.items():
        if clave == "ids_objetivo" and params["tipo_modo"] == 0:
            opciones[clave] = []
            continue
        valores = conn.execute(consulta, params).scalars().all()
        opciones[clave] = [str(v).strip() for v in valores if str(v).strip()]
    opciones["tipos_objetivo"] = tipos_objetivo.opciones(opciones["tipos_objetivo"])
    return opciones


def listar_agencias(
    conn: Connection, agencias: tuple[str, ...] | None
) -> list[dict[str, str]]:
    """Agencias que el usuario puede consultar, no solo las que tienen eventos: el
    administrador las ve todas (también las inactivas, que pueden tener historia)."""
    consulta = text(
        "SELECT RTRIM(IdAgencia) AS codigo, Codigo AS nombre FROM Organizacion.Agencia "
        "WHERE :todas = 1 OR IdAgencia IN :agencias ORDER BY Codigo"
    ).bindparams(_AGENCIAS)
    filas = conn.execute(consulta, _alcance(agencias)).mappings().all()
    return [
        {"codigo": str(f["codigo"]), "nombre": str(f["nombre"]).strip()} for f in filas
    ]


def eventos_objetivo(
    conn: Connection,
    tipo: str,
    id_objetivo: str,
    agencias: tuple[str, ...] | None,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    params: dict[str, Any] = {"tipo": tipo, "id_objetivo": id_objetivo} | _alcance(
        agencias
    )
    total = conn.execute(_CONTAR_OBJETIVO, params).scalar_one()
    params |= {"offset": (page - 1) * page_size, "page_size": page_size}
    filas = conn.execute(_PAGINA_OBJETIVO, params).mappings().all()
    return [dict(f) for f in filas], int(total)


def obtener_evento(conn: Connection, id_auditoria: int) -> dict[str, Any] | None:
    fila = conn.execute(_EVENTO, {"id": id_auditoria}).mappings().first()
    return dict(fila) if fila else None


def obtener_aprobacion(conn: Connection, id_auditoria: int) -> dict[str, Any] | None:
    """Solicitud vinculada por el detalle del relevo (E0-08) o porque es el objetivo."""
    fila = conn.execute(_APROBACION, {"id": id_auditoria}).mappings().first()
    return dict(fila) if fila else None


def obtener_relacionados(
    conn: Connection,
    correlacion: str,
    id_auditoria: int,
    agencias: tuple[str, ...] | None,
) -> list[dict[str, Any]]:
    """Los demás eventos de la misma petición, del más antiguo al más reciente."""
    params = {"correlacion": correlacion, "id": id_auditoria} | _alcance(agencias)
    return [dict(f) for f in conn.execute(_RELACIONADOS, params).mappings().all()]


def listar_tipos_evento(conn: Connection) -> list[dict[str, Any]]:
    return [dict(f) for f in conn.execute(_TIPOS).mappings().all()]


_USUARIOS_DONDE = """
    FROM Organizacion.Usuarios AS u
    WHERE (:todas = 1 OR u.AgenciaID IN :agencias)
      AND (u.Nombres + ' ' + u.Apellidos LIKE :patron ESCAPE '\\'
           OR u.Email LIKE :patron ESCAPE '\\'
           OR u.Cedula LIKE :prefijo ESCAPE '\\')"""
_CONTAR_USUARIOS = text("SELECT COUNT(*)" + _USUARIOS_DONDE).bindparams(_AGENCIAS)
_PAGINA_USUARIOS = text(
    "SELECT u.UsuarioID, u.Nombres + ' ' + u.Apellidos AS Nombre, u.RolesWorkOS,"
    " RIGHT('000' + CONVERT(varchar(3), u.AgenciaID), 3) AS Agencia"
    + _USUARIOS_DONDE
    + " ORDER BY u.Nombres, u.Apellidos, u.UsuarioID"
    " OFFSET :offset ROWS FETCH NEXT :page_size ROWS ONLY"
).bindparams(_AGENCIAS)


def _escapar_like(texto: str) -> str:
    for c in ("\\", "%", "_", "["):
        texto = texto.replace(c, "\\" + c)
    return texto


def buscar_usuarios(
    conn: Connection,
    q: str,
    agencias: tuple[str, ...] | None,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """Usuarios cuyo nombre, correo o documento coincide; limitados a las agencias del
    consultante cuando no tiene alcance global."""
    seguro = _escapar_like(q.strip())
    ids = [int(a) for a in agencias or () if a.isdigit()]
    params: dict[str, Any] = {
        "todas": 1 if agencias is None else 0,
        "agencias": ids or [0],
        "patron": f"%{seguro}%",
        "prefijo": f"{seguro}%",
    }
    total = conn.execute(_CONTAR_USUARIOS, params).scalar_one()
    params |= {"offset": (page - 1) * page_size, "page_size": page_size}
    filas = conn.execute(_PAGINA_USUARIOS, params).mappings().all()
    return [dict(f) for f in filas], int(total)
