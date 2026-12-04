from datetime import date
from typing import Any

from sqlalchemy import Connection, text

from app.modules.creditos import configuracion
from app.modules.creditos.configuracion_schemas import Clase

# Las tres consultas son de solo lectura. "Vigente" = la fecha de hoy cae entre
# VigenciaDesde y VigenciaHasta (nula = sin fin); "activo" = Estado 'A'.


def _rows(
    conn: Connection, sql: str, params: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(text(sql), params or {}).mappings()]


# CRE-01 / CRE-02: tasas vigentes del tipo de crédito


def tasas_vigentes(
    conn: Connection,
    id_tipo_credito: int,
    hoy: date,
    id_producto: int | None = None,
    id_sub_producto: int | None = None,
) -> list[dict[str, Any]]:
    """Tasas de crédito activas y vigentes vinculadas: las del subproducto si tiene; si
    no, las de su producto. Una tasa sin vincular no rige para nadie."""
    if id_sub_producto is not None:
        vigentes = configuracion.vigente(conn, "tasas", id_sub_producto, hoy)
        if vigentes is not None:
            return _rows(
                conn,
                """
                SELECT c.IdTipoCredito AS id_tipo_credito, t.TasaNominalAnual AS tasa_nominal_anual,
                       t.PlazoMinimoMeses AS plazo_minimo_meses,
                       t.PlazoMaximoMeses AS plazo_maximo_meses,
                       CAST(1 AS bit) AS configurada,
                       CAST(0 AS decimal(6,4)) AS recargo_mora_sobre_tasa,
                       t.MontoMinimo AS monto_minimo, t.MontoMaximo AS monto_maximo
                FROM Credito.fn_TasasConfiguradas(:id,:fecha) t
                JOIN ProductosFinancieros.SubProducto s ON s.IdSubProducto=:id
                JOIN ProductosFinancieros.Producto c ON c.IdProducto=s.IdProducto
                WHERE c.IdTipoCredito=:tipo AND (:producto=0 OR c.IdProducto=:producto)
                """,
                {
                    "id": id_sub_producto,
                    "fecha": hoy,
                    "tipo": id_tipo_credito,
                    "producto": id_producto or 0,
                },
            )
    return tasas_heredadas(conn, id_tipo_credito, hoy, id_producto, id_sub_producto)


def tasas_heredadas(
    conn: Connection,
    id_tipo_credito: int,
    hoy: date,
    id_producto: int | None,
    id_sub_producto: int | None,
) -> list[dict[str, Any]]:
    return _rows(
        conn,
        """
        WITH vinculadas AS (
            SELECT v.IdTasaInteres,
                   CASE WHEN v.IdSubProducto IS NOT NULL THEN 1 ELSE 2 END AS nivel
            FROM ProductosFinancieros.ProductoTasaInteres AS v
            JOIN Credito.TasaInteres AS tv
              ON tv.IdTasaInteres = v.IdTasaInteres
             AND tv.Estado = 'A' AND tv.TipoTasa = 'CREDITO'
            WHERE v.Estado = 'A'
              AND (v.IdSubProducto = :id_sub
                   OR v.IdProducto = COALESCE(NULLIF(CAST(:id_producto AS int),0),
                          (SELECT s.IdProducto FROM ProductosFinancieros.SubProducto AS s
                           WHERE s.IdSubProducto = :id_sub)))
        ),
        nivel AS (SELECT MIN(nivel) AS n FROM vinculadas)
        SELECT t.IdTipoCredito AS id_tipo_credito,
               t.TasaNominalAnual AS tasa_nominal_anual,
               t.PlazoMaximoMeses AS plazo_maximo_meses,
               t.RecargoMoraSobreTasa AS recargo_mora_sobre_tasa,
               t.MontoMinimo AS monto_minimo,
               t.MontoMaximo AS monto_maximo
        FROM Credito.TasaInteres AS t
        WHERE t.IdTipoCredito = :id_tipo_credito
          AND t.TipoTasa = 'CREDITO'
          AND t.Estado = 'A'
          AND t.VigenciaDesde <= :hoy
          AND (t.VigenciaHasta IS NULL OR t.VigenciaHasta >= :hoy)
          AND t.IdTasaInteres IN (SELECT IdTasaInteres FROM vinculadas
                                  WHERE nivel = (SELECT n FROM nivel))
        ORDER BY t.IdTasaInteres
        """,
        {
            "id_tipo_credito": id_tipo_credito,
            "hoy": hoy,
            "id_producto": id_producto or 0,
            "id_sub": id_sub_producto or 0,
        },
    )


def seguros_activos(
    conn: Connection, id_tipo_credito: int, hoy: date
) -> list[dict[str, Any]]:
    return _rows(
        conn,
        """
        SELECT s.IdSeguro AS id,
               s.CodigoSeguro AS codigo,
               s.Nombre AS nombre,
               s.TipoCalculo AS tipo_calculo,
               s.Valor AS valor,
               s.IdCuentaContable AS id_cuenta_contable,
               tcs.EsObligatorio AS obligatorio
        FROM Credito.TipoCreditoSeguro tcs
        JOIN Credito.Seguro s ON s.IdSeguro = tcs.IdSeguro
        WHERE tcs.IdTipoCredito = :id_tipo_credito
          AND tcs.Estado = 'A'
          AND s.Estado = 'A'
          AND s.VigenciaDesde <= :hoy
          AND (s.VigenciaHasta IS NULL OR s.VigenciaHasta >= :hoy)
        ORDER BY s.IdSeguro
        """,
        {"id_tipo_credito": id_tipo_credito, "hoy": hoy},
    )


def impuestos_activos(
    conn: Connection, id_tipo_credito: int, hoy: date
) -> list[dict[str, Any]]:
    # TipoCreditoImpuesto no tiene EsObligatorio: un impuesto siempre se cobra
    return _rows(
        conn,
        """
        SELECT i.IdImpuesto AS id,
               i.CodigoImpuesto AS codigo,
               i.Nombre AS nombre,
               i.TipoCalculo AS tipo_calculo,
               i.Valor AS valor,
               i.IdCuentaContable AS id_cuenta_contable,
               CAST(1 AS bit) AS obligatorio
        FROM Credito.TipoCreditoImpuesto tci
        JOIN Credito.Impuesto i ON i.IdImpuesto = tci.IdImpuesto
        WHERE tci.IdTipoCredito = :id_tipo_credito
          AND tci.Estado = 'A'
          AND i.Estado = 'A'
          AND i.VigenciaDesde <= :hoy
          AND (i.VigenciaHasta IS NULL OR i.VigenciaHasta >= :hoy)
        ORDER BY i.IdImpuesto
        """,
        {"id_tipo_credito": id_tipo_credito, "hoy": hoy},
    )


def rubros_configurados(
    conn: Connection, clase: Clase, id_sub: int, fecha: date
) -> list[dict[str, Any]] | None:
    filas = _rows(
        conn,
        """
        SELECT c.IdConfiguracion AS version, r.[key] AS posicion,
               JSON_VALUE(r.value,'$.codigo') AS codigo,
               JSON_VALUE(r.value,'$.nombre') AS nombre,
               JSON_VALUE(r.value,'$.tipoCalculo') AS tipo_calculo,
               TRY_CONVERT(decimal(18,4),JSON_VALUE(r.value,'$.valor')) AS valor,
               TRY_CONVERT(decimal(18,2),JSON_VALUE(r.value,'$.montoDesde')) AS monto_desde,
               TRY_CONVERT(decimal(18,2),JSON_VALUE(r.value,'$.montoHasta')) AS monto_hasta,
               CAST(CASE WHEN JSON_VALUE(r.value,'$.obligatorio')='true' THEN 1 ELSE 0 END AS bit) AS obligatorio
        FROM Credito.fn_ConfiguracionVigente(:clase,:id,:fecha) c
        OUTER APPLY OPENJSON(c.Filas) r
        ORDER BY TRY_CONVERT(int,r.[key])
        """,
        {"clase": clase, "id": id_sub, "fecha": fecha},
    )
    if not filas:
        return None
    return [
        {
            **fila,
            "id": fila["version"] * 100 + int(fila["posicion"]) + 1,
        }
        for fila in filas
        if fila["posicion"] is not None
    ]
