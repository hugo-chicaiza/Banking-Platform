"""Catálogo de direcciones: códigos estables y nombres editables."""

from sqlalchemy import Connection, text

from app.core.api.errors import problema
from app.core.api.schemas import CamelModel
from app.modules.parametros.service import hoy


class TipoDireccion(CamelModel):
    codigo: str
    nombre: str
    estado: str


_COLUMNAS_VIGENCIA = text("""
    SELECT COUNT(*) FROM sys.columns
    WHERE object_id=OBJECT_ID(N'Catalogo.TipoDireccion',N'U')
      AND name IN (N'VigenciaDesde',N'VigenciaHasta')
""")
_LISTAR_VIGENCIA = text("""
    SELECT Codigo, Nombre,
           CASE WHEN Estado='A'
                  AND (VigenciaDesde IS NULL OR VigenciaDesde<=:hoy)
                  AND (VigenciaHasta IS NULL OR VigenciaHasta>=:hoy)
                THEN 'A' ELSE 'I' END AS Estado
    FROM Catalogo.TipoDireccion ORDER BY Nombre
""")
_VALIDAR_VIGENCIA = text("""
    SELECT Codigo FROM Catalogo.TipoDireccion
    WHERE Codigo=:codigo AND Estado='A'
      AND (VigenciaDesde IS NULL OR VigenciaDesde<=:hoy)
      AND (VigenciaHasta IS NULL OR VigenciaHasta>=:hoy)
""")


def tiene_vigencia(conn: Connection) -> bool:
    """Compatibilidad durante la instalación manual de las dos columnas."""
    if getattr(getattr(conn, "dialect", None), "name", None) != "mssql":
        return False
    columnas = conn.execute(_COLUMNAS_VIGENCIA).scalar_one()
    if columnas == 1:
        raise problema(
            503, "CATALOGO_NO_DISPONIBLE", "El esquema de vigencias está incompleto."
        )
    return columnas == 2


def listar(conn: Connection) -> list[TipoDireccion]:
    # Se incluyen inactivos para reconocer los tipos de direcciones ya guardadas.
    if tiene_vigencia(conn):
        filas = conn.execute(_LISTAR_VIGENCIA, {"hoy": hoy()}).mappings()
    else:
        filas = conn.execute(
            text(
                "SELECT Codigo, Nombre, Estado FROM Catalogo.TipoDireccion ORDER BY Nombre"
            )
        ).mappings()
    return [
        TipoDireccion(codigo=f["Codigo"], nombre=f["Nombre"], estado=f["Estado"])
        for f in filas
    ]


def validar_activo(conn: Connection, codigo: str) -> None:
    if tiene_vigencia(conn):
        existe = conn.execute(
            _VALIDAR_VIGENCIA, {"codigo": codigo, "hoy": hoy()}
        ).scalar()
    else:
        existe = conn.execute(
            text(
                "SELECT Codigo FROM Catalogo.TipoDireccion WHERE Codigo=:codigo AND Estado='A'"
            ),
            {"codigo": codigo},
        ).scalar()
    if existe != codigo:
        raise problema(
            422,
            "TIPO_DIRECCION_INVALIDO",
            "Selecciona un tipo de dirección activo y vigente del catálogo.",
        )
