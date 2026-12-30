from datetime import date
from typing import Any

from sqlalchemy import Connection, column, or_, select, table, text

from app.modules.catalogos import vigencia_ubicaciones, vigencias
from app.modules.catalogos.subproductos import tipo_tarjeta_de
from app.modules.parametros.service import hoy


def _rows(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(text(sql), params or {}).mappings()]


def listar_paises(conn: Connection) -> list[dict[str, Any]]:
    sql = """
        SELECT CodigoPais AS codigo_pais, CodigoNumerico AS codigo_numerico,
               NombrePais AS nombre_pais
        FROM Catalogo.Paises
        WHERE Estado = 'A'
    """
    params = {}
    if vigencias.instalada(conn, "Catalogo.Paises"):
        sql += """ AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
                   AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)"""
        params["fecha"] = vigencia_ubicaciones.hoy()
    return _rows(conn, sql + " ORDER BY NombrePais", params)


def listar_denominaciones(conn: Connection) -> list[dict[str, Any]]:
    # CAT-05: solo activas; billetes primero, luego valor descendente (orden de conteo)
    return _rows(
        conn,
        """
        SELECT IdDenominacion AS id_denominacion, TipoPieza AS tipo_pieza,
               Valor AS valor, Descripcion AS descripcion
        FROM Catalogo.Denominacion
        WHERE Estado = 'A'
        ORDER BY CASE TipoPieza WHEN 'Billete' THEN 0 ELSE 1 END, Valor DESC
        """,
    )


def listar_tipos_movimiento_caja(conn: Connection) -> list[dict[str, Any]]:
    # CAT-10: solo activos (Estado desde la migración 20261116)
    return _rows(
        conn,
        """
        SELECT IdTipoMovimientoCaja AS id_tipo_movimiento_caja, Codigo AS codigo,
               Descripcion AS descripcion, Naturaleza AS naturaleza
        FROM Caja.TipoMovimientoCaja
        WHERE Estado = 'A'
        ORDER BY Naturaleza, Codigo
        """,
    )


def listar_actividades_economicas(conn: Connection) -> list[dict[str, Any]]:
    # CAT-03: divisiones CIIU activas (nivel 2) con su sección; el frontend agrupa por
    # sección. Las secciones (nivel 1) solo agrupan: un cliente no se registra con una.
    return _rows(
        conn,
        """
        SELECT a.IdActividadEconomica AS id_actividad_economica,
               a.Descripcion AS descripcion, a.AreaActividad AS area_actividad,
               a.CodigoCIIU AS codigo_ciiu, s.CodigoCIIU AS codigo_seccion,
               s.Descripcion AS seccion, a.VersionCIIU AS version_ciiu
        FROM Catalogo.ActividadEconomica AS a
        LEFT JOIN Catalogo.ActividadEconomica AS s
            ON s.IdActividadEconomica = a.IdActividadPadre
        WHERE a.Estado = 'A' AND (a.Nivel = 2 OR a.Nivel IS NULL)
          AND a.VigenciaDesde <= :fecha
          AND (a.VigenciaHasta IS NULL OR a.VigenciaHasta >= :fecha)
          AND (a.Nivel IS NULL OR (s.Estado = 'A' AND s.VigenciaDesde <= :fecha
               AND (s.VigenciaHasta IS NULL OR s.VigenciaHasta >= :fecha)))
        ORDER BY s.CodigoCIIU, a.CodigoCIIU, a.Descripcion
        """,
        {"fecha": hoy()},
    )


def listar_tipos_antecedente(
    conn: Connection, *, incluir_historicos: bool = False
) -> list[dict[str, Any]]:
    # CAT-04: puede_impedir_vinculacion solo informa; la regla que bloquea vive en C-08
    sql = """
        SELECT IdTipoAntecedente AS id_tipo_antecedente, Nombre AS nombre,
               Categoria AS categoria, GrupoCOIP AS grupo_coip,
               PuedeImpedirVinculacion AS puede_impedir_vinculacion
        FROM Catalogo.TipoAntecedente
        WHERE (:historicos=1 OR Estado = 'Activo')
    """
    params: dict[str, Any] = {"historicos": incluir_historicos}
    if vigencias.instalada(conn, "Catalogo.TipoAntecedente"):
        sql += """ AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
                   AND (:historicos=1 OR VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)"""
        params["fecha"] = hoy()
    return _rows(conn, sql + " ORDER BY GrupoCOIP, Nombre", params)


# Edad mínima que rige para un subproducto `s` de un producto `p` (la más alta de):
#   - la del subproducto (SubProducto.EdadMinima);
#   - en tarjetas, la de su red (Red.EdadMinima);
#   - en créditos, la política EDAD_MINIMA vigente en Parametros (la misma
#     regla que aplica usp_EvaluarSolicitudCredito al evaluar).
# La edad máxima es solo la del subproducto. El bloque (LEFT JOIN r, OUTER APPLY pol,
# CROSS APPLY e con e.EdadMinima) va repetido literal en cada consulta: el SQL no se arma con texto.


def reglas_edad(conn: Connection, id_sub: int) -> dict[str, Any]:
    """Las tres fuentes de la edad mínima de un subproducto y la que rige."""
    filas = _rows(
        conn,
        """
        SELECT s.EdadMinima AS subproducto, r.EdadMinima AS red,
               pol.Valor AS politica, e.EdadMinima AS efectiva,
               s.EdadMaxima AS maxima
        FROM ProductosFinancieros.SubProducto AS s
        JOIN ProductosFinancieros.Producto AS p ON p.IdProducto = s.IdProducto
        LEFT JOIN ProductosFinancieros.Red AS r
               ON r.IdRed = p.IdRed AND p.TipoProducto = 'Tarjeta'
        OUTER APPLY (
            SELECT f.Fecha
            FROM Contabilidad.FechaContable f
            WHERE p.TipoProducto = 'Credito'
              AND f.IdFechaContable = Contabilidad.fn_IdFechaContable(
                  CONVERT(datetime2,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'))
        ) AS fc
        OUTER APPLY (
            SELECT CAST(pp.Valor AS int) AS Valor
            FROM Credito.fn_PoliticaVigente(fc.Fecha) AS pp
            WHERE pp.Clave = 'EDAD_MINIMA'
        ) AS pol
        CROSS APPLY (
            SELECT MAX(v) AS EdadMinima
            FROM (VALUES (CAST(s.EdadMinima AS int)), (CAST(r.EdadMinima AS int)),
                         (pol.Valor)) AS x (v)
        ) AS e
        WHERE s.IdSubProducto = :id
        """,
        {"id": id_sub},
    )
    return filas[0] if filas else {}


def listar_productos(
    conn: Connection,
    tipo: str | None,
    tipo_tarjeta: str | None = None,
    edad: int | None = None,
) -> list[dict[str, Any]]:
    # CAT-07: solo activos; los campos que no aplican al tipo van en NULL. Cada
    # producto lleva sus subproductos activos (lo que el asesor puede ofrecer).
    # tipo_tarjeta deja solo productos Tarjeta y sus subproductos de ese tipo
    if tipo_tarjeta is not None:
        tipo = "Tarjeta"
    productos = _rows(
        conn,
        """
        SELECT p.IdProducto AS id_producto, CodigoProducto AS codigo_producto,
               NombreProducto AS nombre_producto, Descripcion AS descripcion,
               TipoProducto AS tipo_producto,
               CASE WHEN TipoProducto = 'Cuenta'
                    THEN MontoAperturaMinimo END AS monto_apertura_minimo,
               CASE WHEN TipoProducto = 'Credito'
                    THEN IdTipoCredito END AS id_tipo_credito,
               CASE WHEN TipoProducto = 'Tarjeta' THEN IdRed END AS id_red,
               CASE WHEN tp.Codigo='CERTIFICADO_APORTACION' THEN tp.Codigo
                    WHEN TipoProducto='Cuenta' THEN p.TipoCuenta END AS tipo_cuenta,
               tp.Codigo AS codigo_tipo_producto,
               PermiteOperacionesPresenciales AS permite_operaciones_presenciales
        FROM ProductosFinancieros.Producto p
        LEFT JOIN ProductosFinancieros.TipoProducto tp ON tp.IdTipoProducto=p.IdTipoProducto
        WHERE p.Estado = 'A' AND EstadoProducto = 'Activo' AND (:tipo IS NULL OR TipoProducto = :tipo)
        ORDER BY TipoProducto, NombreProducto
        """,
        {"tipo": tipo},
    )
    subproductos = _rows(
        conn,
        """
        SELECT s.IdProducto AS id_producto, s.IdSubProducto AS id_sub_producto,
               s.CodigoSubProducto AS codigo_sub_producto,
               s.NombreSubProducto AS nombre_sub_producto,
               p.TipoProducto AS tipo_producto, p.TipoTarjeta AS tipo_tarjeta_producto
        FROM ProductosFinancieros.SubProducto AS s
        JOIN ProductosFinancieros.Producto AS p ON p.IdProducto = s.IdProducto
        LEFT JOIN ProductosFinancieros.Red AS r
               ON r.IdRed = p.IdRed AND p.TipoProducto = 'Tarjeta'
        OUTER APPLY (
            SELECT f.Fecha
            FROM Contabilidad.FechaContable f
            WHERE p.TipoProducto = 'Credito'
              AND f.IdFechaContable = Contabilidad.fn_IdFechaContable(
                  CONVERT(datetime2,SYSDATETIMEOFFSET() AT TIME ZONE 'SA Pacific Standard Time'))
        ) AS fc
        OUTER APPLY (
            SELECT CAST(pp.Valor AS int) AS Valor
            FROM Credito.fn_PoliticaVigente(fc.Fecha) AS pp
            WHERE pp.Clave = 'EDAD_MINIMA'
        ) AS pol
        CROSS APPLY (
            SELECT MAX(v) AS EdadMinima
            FROM (VALUES (CAST(s.EdadMinima AS int)), (CAST(r.EdadMinima AS int)),
                         (pol.Valor)) AS x (v)
        ) AS e
        WHERE s.Estado = 'A' AND p.Estado = 'A'
          AND s.EstadoSubProducto = 'Activo' AND p.EstadoProducto = 'Activo'
          AND (:tipo IS NULL OR p.TipoProducto = :tipo)
          -- Elegibilidad: edad -1 = cliente sin fecha de nacimiento (solo sin límites)
          AND (:edad IS NULL
               OR (:edad >= 0 AND (e.EdadMinima IS NULL OR :edad >= e.EdadMinima)
                   AND (s.EdadMaxima IS NULL OR :edad <= s.EdadMaxima))
               OR (:edad < 0 AND e.EdadMinima IS NULL AND s.EdadMaxima IS NULL))
        ORDER BY s.NombreSubProducto
        """,
        {"tipo": tipo, "edad": edad},
    )
    por_producto: dict[int, list[dict[str, Any]]] = {}
    for sub in subproductos:
        es_tarjeta = sub.pop("tipo_producto") == "Tarjeta"
        del_producto = sub.pop("tipo_tarjeta_producto", None)
        sub["tipo_tarjeta"] = (
            tipo_tarjeta_de(sub["codigo_sub_producto"], del_producto)
            if es_tarjeta
            else None
        )
        if tipo_tarjeta is None or sub["tipo_tarjeta"] == tipo_tarjeta:
            por_producto.setdefault(sub.pop("id_producto"), []).append(sub)
    for producto in productos:
        producto["subproductos"] = por_producto.get(producto["id_producto"], [])
    if tipo_tarjeta is not None or edad is not None:
        # Solo los productos que tienen algo que ofrecer (de ese tipo o a ese cliente)
        productos = [p for p in productos if p["subproductos"]]
    return productos


_SISTEMAS_AMORTIZACION = table(
    "SistemaAmortizacion",
    column("Codigo"),
    column("Nombre"),
    column("Descripcion"),
    column("Estado"),
    column("VigenciaDesde"),
    column("VigenciaHasta"),
    schema="Catalogo",
)


def listar_sistemas_amortizacion(
    conn: Connection, *, bloquear: bool = False
) -> list[dict[str, Any]]:
    tabla = _SISTEMAS_AMORTIZACION
    campos = tabla.c
    consulta = (
        select(
            campos.Codigo.label("codigo"),
            campos.Nombre.label("nombre"),
            campos.Descripcion.label("descripcion"),
        )
        .where(campos.Estado == "A")
        .order_by(campos.Nombre)
    )
    if bloquear:
        consulta = consulta.with_hint(tabla, "WITH (HOLDLOCK)", dialect_name="mssql")
    if vigencias.instalada(conn, "Catalogo.SistemaAmortizacion"):
        fecha = hoy()
        consulta = consulta.where(
            or_(campos.VigenciaDesde.is_(None), campos.VigenciaDesde <= fecha),
            or_(campos.VigenciaHasta.is_(None), campos.VigenciaHasta >= fecha),
        )
    return [dict(fila) for fila in conn.execute(consulta).mappings()]


_TASAS = """
    SELECT t.IdTasaInteres AS id_tasa_interes, t.TipoTasa AS tipo_tasa,
           t.IdTipoCredito AS id_tipo_credito,
           tc.Nombre AS nombre_tipo_credito, t.TasaNominalAnual AS tasa_nominal_anual,
           t.RecargoMoraSobreTasa AS recargo_mora_sobre_tasa,
           t.PlazoMaximoMeses AS plazo_maximo_meses, t.MontoMinimo AS monto_minimo,
           t.MontoMaximo AS monto_maximo, t.VigenciaDesde AS vigencia_desde,
           t.VigenciaHasta AS vigencia_hasta,
           CAST(CASE WHEN t.VigenciaDesde <= :hoy
                      AND (t.VigenciaHasta IS NULL OR t.VigenciaHasta >= :hoy)
                THEN 1 ELSE 0 END AS bit) AS vigente
    FROM Credito.TasaInteres AS t
    LEFT JOIN Credito.TipoCredito AS tc ON tc.IdTipoCredito = t.IdTipoCredito
"""


def listar_tasas_interes(
    conn: Connection,
    hoy: date,
    id_tipo_credito: int | None = None,
    tipo_tasa: str | None = None,
) -> list[dict[str, Any]]:
    return _rows(
        conn,
        _TASAS
        + """
        WHERE t.Estado = 'A' AND (:tipo IS NULL OR t.IdTipoCredito = :tipo)
          AND (:tipo_tasa IS NULL OR t.TipoTasa = :tipo_tasa)
        ORDER BY t.TipoTasa, tc.Nombre, t.VigenciaDesde DESC, t.MontoMinimo
        """,
        {"hoy": hoy, "tipo": id_tipo_credito, "tipo_tasa": tipo_tasa},
    )


def obtener_tasa_interes(
    conn: Connection, id_tasa: int, hoy: date
) -> dict[str, Any] | None:
    filas = _rows(
        conn, _TASAS + " WHERE t.IdTasaInteres = :id", {"hoy": hoy, "id": id_tasa}
    )
    return filas[0] if filas else None


def insertar_tasa_interes(conn: Connection, datos: dict[str, Any]) -> int:
    return int(
        conn.execute(
            text(
                """
                INSERT INTO Credito.TasaInteres (
                    TipoTasa, IdTipoCredito, PlazoMaximoMeses, TasaNominalAnual, RecargoMoraSobreTasa,
                    MontoMinimo, MontoMaximo, VigenciaDesde, VigenciaHasta)
                OUTPUT inserted.IdTasaInteres
                VALUES (:tipo_tasa, :id_tipo_credito, :plazo_maximo_meses, :tasa_nominal_anual,
                        :recargo_mora_sobre_tasa, :monto_minimo, :monto_maximo,
                        :vigencia_desde, :vigencia_hasta)
                """
            ),
            datos,
        ).scalar_one()
    )


def existe_tipo_credito_activo(conn: Connection, id_tipo_credito: int) -> bool:
    return bool(
        _rows(
            conn,
            "SELECT 1 AS x FROM Credito.TipoCredito WHERE IdTipoCredito = :id AND Estado = 'A'",
            {"id": id_tipo_credito},
        )
    )


def listar_redes(conn: Connection) -> list[dict[str, Any]]:
    # Redes de tarjeta activas: las que puede elegir un producto Tarjeta
    return _rows(
        conn,
        """
        SELECT IdRed AS id_red, CodigoRed AS codigo_red, Nombre AS nombre
        FROM ProductosFinancieros.Red
        WHERE Estado = 'A'
        ORDER BY Nombre
        """,
    )


def listar_canales(conn: Connection) -> list[dict[str, Any]]:
    # CAT-08: solo canales activos, ordenados por nombre.
    return _rows(
        conn,
        """
        SELECT
            IdCanal AS id_canal,
            CodigoCanal AS codigo_canal,
            NombreCanal AS nombre_canal,
            RequiereTarjeta AS requiere_tarjeta,
            RequierePin AS requiere_pin,
            RequiereTerminal AS requiere_terminal,
            RequiereJornadaCaja AS requiere_jornada_caja,
            ModoDigitalPresencial AS modo
        FROM Canal.Canal
        WHERE Estado = 'A'
        ORDER BY NombreCanal ASC""",
    )


def listar_agencias(conn: Connection) -> list[dict[str, Any]]:
    # CAT-06: la tabla Agencia no tiene Nombre; se usa Codigo como nombre (acordado
    # con el equipo). Provincia y ciudad vienen de Catalogo.Ciudad.
    # Orden: Matriz primero, luego por código (no depende de cómo se nombre el código).
    return _rows(
        conn,
        """
        SELECT a.IdAgencia AS id_agencia, a.Codigo AS codigo,
               a.Codigo AS nombre, a.TipoAgencia AS tipo_agencia,
               c.Provincia AS provincia, c.Nombre AS ciudad,
               a.Estado AS estado
        FROM Organizacion.Agencia AS a
        JOIN Catalogo.Ciudad AS c ON c.IdCiudad = a.IdCiudad
        WHERE a.Estado = 'A'
        ORDER BY CASE a.TipoAgencia WHEN 'Matriz' THEN 0 ELSE 1 END, a.Codigo
        """,
    )


def listar_tipos_credito(conn: Connection) -> list[dict[str, Any]]:
    # CAT-09: solo tipos activos, ordenados por nombre. Las condiciones
    # (tasa, plazo, montos) se piden con CRE-01.
    return _rows(
        conn,
        """
        SELECT IdTipoCredito AS id_tipo_credito,
               CodigoTipoCredito AS codigo_tipo_credito,
               Nombre AS nombre,
               Descripcion AS descripcion
        FROM Credito.TipoCredito
        WHERE Estado = 'A'
        ORDER BY Nombre
        """,
    )


def _escapar_like(valor: str) -> str:
    # '!' es el carácter de escape; evita que %, _ y [ actúen como comodines.
    for caracter in ("!", "%", "_", "["):
        valor = valor.replace(caracter, "!" + caracter)
    return valor


def existe_pais(conn: Connection, codigo_pais: str) -> bool:
    return vigencia_ubicaciones.pais_seleccionable(conn, codigo_pais)


def listar_ciudades(
    conn: Connection, codigo_pais: str, q: str | None = None
) -> list[dict[str, Any]]:
    sql = """
        SELECT IdCiudad AS id_ciudad, CodigoPais AS codigo_pais,
               Nombre AS nombre, Provincia AS provincia
        FROM Catalogo.Ciudad
        WHERE CodigoPais = :codigo AND Estado = 'A'
    """
    params: dict[str, Any] = {"codigo": codigo_pais}
    if vigencias.instalada(conn, "Catalogo.Ciudad"):
        sql += """ AND (VigenciaDesde IS NULL OR VigenciaDesde<=:fecha)
                   AND (VigenciaHasta IS NULL OR VigenciaHasta>=:fecha)"""
        params["fecha"] = vigencia_ubicaciones.hoy()
    if q:
        # Sin mayúsculas ni tildes: la colación de la tabla distingue tildes.
        sql += " AND Nombre COLLATE Latin1_General_CI_AI LIKE :patron ESCAPE '!'"
        params["patron"] = f"%{_escapar_like(q)}%"
    sql += " ORDER BY Provincia, Nombre"
    return _rows(conn, sql, params)


def listar_comisiones(conn: Connection) -> list[dict[str, Any]]:
    """Comisiones y recargos activos: los que se pueden vincular a un producto."""
    return _rows(
        conn,
        """
        SELECT c.IdComision AS id_comision, c.CodigoComision AS codigo_comision,
               c.TipoComision AS tipo_comision, c.TipoCalculo AS tipo_calculo,
               v.Valor AS valor, ca.NombreCanal AS nombre_canal, c.Descripcion AS descripcion,
               c.Naturaleza AS naturaleza, c.IdGrupoProducto AS id_grupo_producto,
               c.Categoria AS categoria, g.Codigo AS grupo
        FROM Transacciones.Comisiones AS c
        JOIN Transacciones.vw_ComisionValorPresentacion AS v ON v.IdComision = c.IdComision
        JOIN Canal.Canal AS ca ON ca.IdCanal = c.IdCanal
        LEFT JOIN ProductosFinancieros.GrupoProducto AS g
          ON g.IdGrupoProducto = c.IdGrupoProducto
        WHERE c.Estado = 'A'
        ORDER BY c.TipoComision, c.CodigoComision
        """,
    )


def listar_seguros(conn: Connection) -> list[dict[str, Any]]:
    return _rows(
        conn,
        """
        SELECT IdSeguro AS id_seguro, CodigoSeguro AS codigo_seguro, Nombre AS nombre,
               Aseguradora AS aseguradora, TipoCalculo AS tipo_calculo, Valor AS valor,
               IdGrupoProducto AS id_grupo_producto
        FROM Credito.Seguro
        WHERE Estado = 'A'
        ORDER BY Nombre
        """,
    )


def perfil_cliente(conn: Connection, id_cliente: int) -> tuple[str, date | None] | None:
    """Tipo y fecha de nacimiento del cliente, si existe."""
    fila = conn.execute(
        text(
            "SELECT TipoCliente, FechaNacimiento FROM Clientes.Cliente WHERE IdCliente = :id"
        ),
        {"id": id_cliente},
    ).first()
    return (fila[0], fila[1]) if fila is not None else None
