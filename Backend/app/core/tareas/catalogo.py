"""Tareas por entidad.

`Sistema.Tarea` es el catálogo común; `Sistema.TareaEntidad` guarda lo que cada entidad
cambia (estado y horario). Sin fila propia, o con un valor nulo, vale el del catálogo:
una entidad nueva queda configurada sin sembrar nada y sigue recibiendo lo que las
migraciones añadan al catálogo.
"""

from app.core.database.entidad import ENTIDAD_SQL, Entidad, entidades_activas

PRINCIPAL = 1
# Trabajan sobre recursos que no separan entidad: corren una sola vez, en la principal.
# CLI_ARCHIVOS_HUERFANOS: un solo almacén de documentos. SES_CIERRE_VENCIDAS: la
# actividad de sesión es técnica (sin IdEntidad).
GLOBALES = ("CLI_ARCHIVOS_HUERFANOS", "SES_CIERRE_VENCIDAS")

# WorkOS publica un flujo por entorno, compartido por las organizaciones.
GLOBALES += ("SEG_EVENTOS_WORKOS",)

_EN_LISTA = ", ".join(f"'{c}'" for c in GLOBALES)

# Configuración vigente para la entidad de la conexión; se usa como `FROM {TAREAS_SQL}`.
# Las globales solo existen para la principal.
TAREAS_SQL = f"""(
    SELECT t.Codigo, t.Descripcion, t.Modulo, t.PermiteManual, t.VentanaEsperadaMin,
           COALESCE(p.Programacion, t.Programacion) AS Programacion,
           COALESCE(p.Estado, t.Estado) AS Estado,
           COALESCE(p.HorarioHora, t.HorarioHora) AS HorarioHora,
           COALESCE(p.HorarioIntervaloSeg, t.HorarioIntervaloSeg) AS HorarioIntervaloSeg
    FROM Sistema.Tarea AS t
    LEFT JOIN Sistema.TareaEntidad AS p
      ON p.Codigo = t.Codigo AND p.IdEntidad = {ENTIDAD_SQL}
    WHERE {ENTIDAD_SQL} = {PRINCIPAL} OR t.Codigo NOT IN ({_EN_LISTA})
) AS t"""  # nosec B608 - solo constantes del codigo

# Prefijo del código -> módulo contratable. Los demás (APR, AUD, SES, SIS) son base.
_MODULO_POR_PREFIJO = {
    "ATM06": "atm",
    "CLI": "clientes",
    "CON": "contabilidad",
    "CRE": "creditos",
    "CTA": "cuentas",
    "TAR": "tarjetas",
}


def modulo_de(codigo: str) -> str | None:
    """None: tarea base o global, corre siempre."""
    if codigo in GLOBALES:
        return None
    return _MODULO_POR_PREFIJO.get(codigo.partition("_")[0])


def omitida(codigo: str) -> bool:
    """La entidad en curso no tiene contratado el módulo de la tarea."""
    modulo = modulo_de(codigo)
    if modulo is None:
        return False
    from app.core.security import modulos

    return modulo not in modulos.contratados()


def entidades_de(codigo: str) -> list[Entidad]:
    """En qué entidades corre la tarea."""
    activas = sorted(entidades_activas(), key=lambda e: e.id)
    return [e for e in activas if e.id == PRINCIPAL] if codigo in GLOBALES else activas


def organizacion_de(entidad: Entidad) -> str:
    """Organización de WorkOS de la entidad. Solo la principal puede tomarla de la
    configuración mientras el registro no la tenga."""
    if entidad.organizacion:
        return entidad.organizacion
    if entidad.id != PRINCIPAL:
        raise LookupError("La entidad no tiene organización registrada")
    from app.integrations.workos_client import get_organizacion_id

    return get_organizacion_id()
