"""Canal y país de una operación, resueltos desde los catálogos institucionales.

Sustituye la configuración por variables de entorno: el canal se identifica por su
código (`Canal.Canal.CodigoCanal`) y el país de origen sale de la agencia que registra
la operación (`Organizacion.Agencia` → `Catalogo.Ciudad` → `Catalogo.Paises`). Ambas
consultas corren en la conexión y la transacción del llamador y fallan cerradas (503).
"""

from sqlalchemy import Connection, text

from app.core.api.errors import problema


def id_canal(conn: Connection, codigo: str) -> int:
    """Id del canal activo con ese código."""
    filas = conn.execute(
        text("""
            SELECT IdCanal FROM Canal.Canal WITH (HOLDLOCK)
            WHERE CodigoCanal = :codigo AND Estado = 'A'
        """),
        {"codigo": codigo},
    ).all()
    if len(filas) != 1 or int(filas[0][0]) <= 0:
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            f"El canal {codigo} no está configurado o no está activo.",
        )
    return int(filas[0][0])


def pais_agencia(conn: Connection, agencia: str) -> str:
    """Código ISO alfa-3 del país de la ciudad de la agencia."""
    pais = conn.execute(
        text("""
            SELECT p.CodigoPais
            FROM Organizacion.Agencia AS a
            JOIN Catalogo.Ciudad AS c ON c.IdCiudad = a.IdCiudad
            JOIN Catalogo.Paises AS p ON p.CodigoPais = c.CodigoPais
            WHERE a.IdAgencia = :agencia AND p.Estado = 'A'
        """),
        {"agencia": agencia},
    ).scalar_one_or_none()
    codigo = str(pais or "").strip()
    if len(codigo) != 3 or not codigo.isascii() or not codigo.isalpha():
        raise problema(
            503,
            "CONFIGURACION_INCOMPLETA",
            "La agencia no tiene un país activo en el catálogo.",
        )
    return codigo
