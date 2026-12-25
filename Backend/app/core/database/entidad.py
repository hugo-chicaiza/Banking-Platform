"""Entidad de la sesión SQL (multientidad).

Sin contexto vale 1, igual que el DEFAULT de la fase 1; la fase 2 fija el contexto.
"""

ENTIDAD_SQL = "ISNULL(CONVERT(smallint, SESSION_CONTEXT(N'IdEntidad')), 1)"


def declarar_recurso(valor: str) -> str:
    """Declara @recurso, el nombre de un sp_getapplock propio de la entidad.

    `valor` es SQL del propio código (un parámetro enlazado o un literal), nunca un dato.
    """
    return f"DECLARE @recurso nvarchar(255) = CONCAT({valor}, N':', {ENTIDAD_SQL});"
