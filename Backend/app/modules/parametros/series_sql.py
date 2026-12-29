"""Consultas de las series de índices (PAR-I03): las propias de cada cooperativa y las
oficiales, comunes a todas (202612292000). Son las mismas con otra tabla, escritas enteras
para que los verificadores de aislamiento y permisos las lean."""

from dataclasses import dataclass

from sqlalchemy import TextClause, text


@dataclass(frozen=True)
class Consultas:
    tabla: str
    tabla_valor: str
    listar: TextClause
    leer: TextClause
    bloquear: TextClause
    crear: TextClause
    contar: TextClause
    pagina: TextClause
    actuales: TextClause
    cargar: TextClause


PROPIAS = Consultas(
    tabla="Parametros.SerieIndice",
    tabla_valor="Parametros.SerieIndiceValor",
    listar=text(
        """
        SELECT s.Codigo AS codigo, s.Nombre AS nombre, s.Unidad AS unidad,
               s.Periodicidad AS periodicidad, s.Fuente AS fuente,
               u.Fecha AS ultima_fecha, u.Valor AS ultimo_valor
        FROM Parametros.SerieIndice AS s
        OUTER APPLY (
            SELECT TOP (1) v.Fecha, v.Valor
            FROM Parametros.SerieIndiceValor AS v
            WHERE v.IdEntidad = s.IdEntidad AND v.IdSerie = s.IdSerie
            ORDER BY v.Fecha DESC, v.Revision DESC
        ) AS u
        """
    ),
    leer=text(
        """
        SELECT IdSerie AS id_serie, Unidad AS unidad
        FROM Parametros.SerieIndice WHERE Codigo = :codigo
        """
    ),
    bloquear=text(
        """
        SELECT IdSerie AS id_serie, Unidad AS unidad
        FROM Parametros.SerieIndice WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = :codigo
        """
    ),
    crear=text(
        """
        INSERT Parametros.SerieIndice
            (Codigo, Nombre, Unidad, Periodicidad, Fuente, CreadoPor)
        VALUES (:codigo, :nombre, :unidad, :periodicidad, :fuente, :actor)
        """
    ),
    contar=text(
        """
        SELECT CASE WHEN :historial = 1 THEN COUNT(*) ELSE COUNT(DISTINCT Fecha) END
        FROM Parametros.SerieIndiceValor
        WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
        """
    ),
    pagina=text(
        """
        WITH v AS (
            SELECT Fecha, Valor, Revision, CreadoPor, FechaCreacion,
                   MAX(Revision) OVER (PARTITION BY Fecha) AS Ultima
            FROM Parametros.SerieIndiceValor
            WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
        )
        SELECT Fecha AS fecha, Valor AS valor, Revision AS revision, CreadoPor,
               FechaCreacion AS fecha_creacion,
               CAST(CASE WHEN Revision = Ultima THEN 1 ELSE 0 END AS bit) AS vigente
        FROM v
        WHERE :historial = 1 OR Revision = Ultima
        ORDER BY Fecha DESC, Revision DESC
        OFFSET :salto ROWS FETCH NEXT :tamano ROWS ONLY
        """
    ),
    actuales=text(
        """
        SELECT Fecha, Revision, Valor FROM Parametros.SerieIndiceValor
        WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
        ORDER BY Fecha, Revision
        """
    ),
    cargar=text(
        """
        INSERT Parametros.SerieIndiceValor (IdSerie, Fecha, Revision, Valor, CreadoPor)
        SELECT :serie, f.Fecha, f.Revision, f.Valor, :actor
        FROM OPENJSON(:filas) WITH (
            Fecha date '$.fecha', Revision smallint '$.revision',
            Valor decimal(18,8) '$.valor'
        ) AS f
        """
    ),
)

OFICIALES = Consultas(
    tabla="Parametros.SerieOficial",
    tabla_valor="Parametros.SerieOficialValor",
    listar=text(
        """
        SELECT s.Codigo AS codigo, s.Nombre AS nombre, s.Unidad AS unidad,
               s.Periodicidad AS periodicidad, s.Fuente AS fuente,
               u.Fecha AS ultima_fecha, u.Valor AS ultimo_valor
        FROM Parametros.SerieOficial AS s
        OUTER APPLY (
            SELECT TOP (1) v.Fecha, v.Valor
            FROM Parametros.SerieOficialValor AS v
            WHERE v.IdSerie = s.IdSerie
            ORDER BY v.Fecha DESC, v.Revision DESC
        ) AS u
        """
    ),
    leer=text(
        """
        SELECT IdSerie AS id_serie, Unidad AS unidad
        FROM Parametros.SerieOficial WHERE Codigo = :codigo
        """
    ),
    bloquear=text(
        """
        SELECT IdSerie AS id_serie, Unidad AS unidad
        FROM Parametros.SerieOficial WITH (UPDLOCK, HOLDLOCK) WHERE Codigo = :codigo
        """
    ),
    crear=text(
        """
        INSERT Parametros.SerieOficial
            (Codigo, Nombre, Unidad, Periodicidad, Fuente, CreadoPor)
        VALUES (:codigo, :nombre, :unidad, :periodicidad, :fuente, :actor)
        """
    ),
    contar=text(
        """
        SELECT CASE WHEN :historial = 1 THEN COUNT(*) ELSE COUNT(DISTINCT Fecha) END
        FROM Parametros.SerieOficialValor
        WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
        """
    ),
    pagina=text(
        """
        WITH v AS (
            SELECT Fecha, Valor, Revision, CreadoPor, FechaCreacion,
                   MAX(Revision) OVER (PARTITION BY Fecha) AS Ultima
            FROM Parametros.SerieOficialValor
            WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
        )
        SELECT Fecha AS fecha, Valor AS valor, Revision AS revision, CreadoPor,
               FechaCreacion AS fecha_creacion,
               CAST(CASE WHEN Revision = Ultima THEN 1 ELSE 0 END AS bit) AS vigente
        FROM v
        WHERE :historial = 1 OR Revision = Ultima
        ORDER BY Fecha DESC, Revision DESC
        OFFSET :salto ROWS FETCH NEXT :tamano ROWS ONLY
        """
    ),
    actuales=text(
        """
        SELECT Fecha, Revision, Valor FROM Parametros.SerieOficialValor
        WHERE IdSerie = :serie AND Fecha BETWEEN :desde AND :hasta
        ORDER BY Fecha, Revision
        """
    ),
    cargar=text(
        """
        INSERT Parametros.SerieOficialValor (IdSerie, Fecha, Revision, Valor, CreadoPor)
        SELECT :serie, f.Fecha, f.Revision, f.Valor, :actor
        FROM OPENJSON(:filas) WITH (
            Fecha date '$.fecha', Revision smallint '$.revision',
            Valor decimal(18,8) '$.valor'
        ) AS f
        """
    ),
)
