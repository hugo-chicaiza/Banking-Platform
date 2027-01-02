"""CLI-I05 (#947): lo que cada cooperativa exige para dar un producto.

La configuración es por subproducto (ProductosFinancieros.SubProductoRequisito) y nace
vacía: sin filas no se exige nada más que la habilitación general del cliente. Un dato
faltante impide abrir; una verificación pendiente admite una excepción temporal, que una
persona pide y otra aprueba (excepcion_requisito.py).
"""

from datetime import date, timedelta
from typing import Any, Literal

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.parametros.calendario import es_habil
from app.modules.parametros.feriados_repository import dias_feriados

DOCUMENTO = "DOCUMENTO:"
# código -> (nombre, admite excepción). Solo lo que es verificación puede quedar pendiente.
FIJOS: dict[str, tuple[str, bool]] = {
    "DOMICILIO": ("Dirección principal", False),
    "ACTIVIDAD_ECONOMICA": ("Actividad económica", False),
    "SITUACION_FINANCIERA": ("Situación financiera vigente", False),
    "CORREO_VERIFICADO": ("Correo verificado", True),
    "IDENTIDAD_VERIFICADA": ("Identidad verificada en la fuente oficial", True),
}
# La identificación y el consentimiento se exigen desde el inicio de la relación.
_CLASES_SIN_EXCEPCION = frozenset(
    {"CONSENTIMIENTO", "IDENTIDAD_ANVERSO", "IDENTIDAD_REVERSO", "PASAPORTE_DATOS"}
)
DIAS_EXCEPCION = 5
_MARGEN = timedelta(days=45)

Estado = Literal["Cumplido", "Exceptuado", "Pendiente"]


class RequisitoCliente(CamelModel):
    codigo: str
    nombre: str
    estado: Estado
    admite_excepcion: bool
    # Fin de la excepción del cliente para este requisito, vigente o ya vencida
    excepcion_hasta: date | None


def admite_excepcion(codigo: str) -> bool:
    if codigo.startswith(DOCUMENTO):
        return codigo.removeprefix(DOCUMENTO) not in _CLASES_SIN_EXCEPCION
    return codigo in FIJOS and FIJOS[codigo][1]


# Un documento de identidad solo se pide a quien se identifica con él, igual que en
# habilitacion.py. Una clase retirada del catálogo ya no se puede subir: no se exige.
_REQUISITOS = text("""
    SELECT r.Codigo AS codigo, clase.Nombre AS nombre_clase, e.Hasta AS excepcion_hasta,
           CASE WHEN e.Desde<=:fecha AND e.Hasta>=:fecha THEN 1 ELSE 0 END AS exceptuado,
           CASE
             WHEN r.ClaseDocumento IS NOT NULL THEN CASE WHEN EXISTS (
                SELECT 1 FROM Clientes.ClienteArchivo AS a
                WHERE a.IdCliente=c.IdCliente AND a.ClaseDocumento=r.ClaseDocumento
                  AND a.Reemplazado=0 AND a.EstadoAnalisis='Limpio'
                  AND (r.AntiguedadMaximaDias IS NULL
                       OR a.FechaSubida>=DATEADD(day,-r.AntiguedadMaximaDias,
                                                 CONVERT(datetime2(0),:fecha)))
                ) THEN 1 ELSE 0 END
             WHEN r.Codigo='DOMICILIO' THEN CASE WHEN EXISTS (
                SELECT 1 FROM Clientes.Direcciones AS d
                WHERE d.IdCliente=c.IdCliente AND d.EsPrincipal=1 AND d.Estado='Activo'
                ) THEN 1 ELSE 0 END
             WHEN r.Codigo='ACTIVIDAD_ECONOMICA'
                THEN CASE WHEN c.IdActividadEconomica IS NOT NULL THEN 1 ELSE 0 END
             WHEN r.Codigo='SITUACION_FINANCIERA' THEN CASE WHEN EXISTS (
                SELECT 1 FROM Credito.SituacionFinanciera AS s
                WHERE s.IdCliente=c.IdCliente AND s.EsVigente=1 AND s.VigenteHasta>=:fecha
                ) THEN 1 ELSE 0 END
             WHEN r.Codigo='CORREO_VERIFICADO'
                THEN CASE WHEN c.Email<>'' AND c.FechaEmailVerificado IS NOT NULL
                          THEN 1 ELSE 0 END
             WHEN r.Codigo='IDENTIDAD_VERIFICADA' THEN CASE WHEN EXISTS (
                SELECT 1 FROM Clientes.ConsultaExterna AS x
                WHERE x.IdCliente=c.IdCliente AND x.Finalidad='CONSULTA_IDENTIDAD'
                  AND x.Resultado='ENCONTRADO') THEN 1 ELSE 0 END
             ELSE 0 END AS cumplido
    FROM ProductosFinancieros.SubProductoRequisito AS r
    JOIN Clientes.Cliente AS c ON c.IdEntidad=r.IdEntidad AND c.IdCliente=:cliente
    LEFT JOIN Catalogo.ClaseDocumentoCliente AS clase ON clase.Codigo=r.ClaseDocumento
    LEFT JOIN Clientes.ExcepcionRequisito AS e
      ON e.IdEntidad=r.IdEntidad AND e.IdCliente=c.IdCliente AND e.Codigo=r.Codigo
    WHERE r.IdSubProducto=:subproducto AND r.TipoCliente IN ('Ambos',c.TipoCliente)
      AND (r.ClaseDocumento IS NULL OR clase.Estado='A')
      AND NOT (c.TipoCliente='Natural' AND (
            c.TipoDocumento IN ('P','PAS')
              AND r.Codigo IN ('DOCUMENTO:IDENTIDAD_ANVERSO','DOCUMENTO:IDENTIDAD_REVERSO')
            OR c.TipoDocumento NOT IN ('P','PAS') AND r.Codigo='DOCUMENTO:PASAPORTE_DATOS'))
    ORDER BY r.Codigo
""")


def _estado(fila: Any) -> Estado:
    if fila["cumplido"]:
        return "Cumplido"
    return (
        "Exceptuado"
        if fila["exceptuado"] and admite_excepcion(fila["codigo"])
        else "Pendiente"
    )


def evaluar(
    conn: Connection, id_cliente: int, id_subproducto: int, fecha: date
) -> list[RequisitoCliente]:
    filas = conn.execute(
        _REQUISITOS,
        {"cliente": id_cliente, "subproducto": id_subproducto, "fecha": fecha},
    ).mappings()
    return [
        RequisitoCliente(
            codigo=f["codigo"],
            nombre=f["nombre_clase"] or FIJOS[f["codigo"]][0],
            estado=_estado(f),
            admite_excepcion=admite_excepcion(f["codigo"]),
            excepcion_hasta=f["excepcion_hasta"],
        )
        for f in filas
    ]


def exigir(conn: Connection, id_cliente: int, id_subproducto: int, fecha: date) -> None:
    """Se llama en la transacción que da el producto: lo faltante impide darlo."""
    faltan = [
        r
        for r in evaluar(conn, id_cliente, id_subproducto, fecha)
        if r.estado == "Pendiente"
    ]
    if faltan:
        raise problema(
            409,
            "REQUISITOS_PRODUCTO_PENDIENTES",
            f"Falta para este producto: {', '.join(r.nombre for r in faltan)}.",
            bloqueos=[f"REQUISITO_PRODUCTO_FALTANTE:{r.codigo}" for r in faltan],
        )


def limite_excepcion(conn: Connection, desde: date, agencia: str | None) -> date:
    """Último día posible: cinco días laborables contados desde el siguiente a `desde`."""
    feriados = dias_feriados(conn, desde, desde + _MARGEN, agencia)
    dia, quedan = desde, DIAS_EXCEPCION
    while quedan:
        dia += timedelta(days=1)
        quedan -= es_habil(dia, feriados)
    return dia
