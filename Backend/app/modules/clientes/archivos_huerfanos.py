"""Recoge los archivos de Clientes, de plantillas de avisos y de Gobierno sin metadatos
después del plazo de gracia. No toca los de otros módulos."""

from datetime import UTC, datetime, timedelta
from json import dumps

from sqlalchemy import Connection, text

from app.core.config.settings import get_settings
from app.core.database.db import get_engine
from app.core.database.entidad import Entidad, en_entidad, registro
from app.core.database.mongo import coleccion
from app.core.documentos.almacen import COLECCION
from app.core.tareas.catalogo import PRINCIPAL
from app.core.tareas.ejecutor import Conteo, TareaRechazada
from app.modules.clientes.archivos import ORIGEN
from app.modules.notificaciones.adjuntos import ORIGEN as ORIGEN_AVISOS
from app.modules.organizacion.expediente import ORIGEN as ORIGEN_GOBIERNO

_GRACIA = timedelta(hours=24)
_LOTE = 200


def ejecutar() -> Conteo:
    if get_settings().creditos_omitir_mongo_plan_pdf:
        return Conteo()  # MongoDB omitido: no hay objetos que recoger
    destino = coleccion(COLECCION)
    if destino is None:
        raise TareaRechazada("Almacenamiento de archivos sin configurar")
    filtro = {
        "origen": {"$in": [ORIGEN, ORIGEN_AVISOS, ORIGEN_GOBIERNO]},
        "creadoEn": {"$lt": datetime.now(UTC) - _GRACIA},
    }
    conteo = Conteo()
    with destino.find(filtro, {"_id": 1}).batch_size(_LOTE) as cursor:
        while lote := [doc["_id"] for doc in cursor.to_list(_LOTE)]:
            referidos = _referidos(lote)
            conteo.procesados += len(lote)
            huerfanos = [clave for clave in lote if clave not in referidos]
            if huerfanos:
                eliminados = destino.delete_many({**filtro, "_id": {"$in": huerfanos}})
                conteo.modificados += eliminados.deleted_count
    return conteo


def _referidos(lote: list[str]) -> set[str]:
    """Claves del lote en uso en cualquier entidad registrada, activa o no: el almacén es
    uno solo. Sin registro legible, falla y no se borra nada."""
    claves: set[str] = set()
    for entidad in registro() or [Entidad(PRINCIPAL)]:
        with en_entidad(entidad), get_engine("cooperativa").connect() as conn:
            claves |= _en_la_entidad(conn, lote)
    return claves


def _en_la_entidad(conn: Connection, lote: list[str]) -> set[str]:
    admite_temporales = (
        conn.exec_driver_sql(
            "SELECT OBJECT_ID(N'Clientes.AdjuntoAlta', N'U')"
        ).scalar_one_or_none()
        is not None
    )
    temporales: set[str] = set()
    if admite_temporales:
        # Conserva primero los trámites aún abiertos. Si una confirmación
        # comenzó antes de vencer, el bloqueo espera su commit antes de
        # consultar ClienteArchivo y protege el objeto recién promovido.
        temporales = set(
            conn.execute(
                text("""
                SELECT a.ClaveAlmacenamiento
                FROM OPENJSON(:lote) WITH (clave varchar(200) '$') AS m
                JOIN Clientes.AdjuntoAlta a ON a.ClaveAlmacenamiento=m.clave
                JOIN Clientes.TramiteAlta t WITH (HOLDLOCK) ON t.IdTramite=a.IdTramite
                WHERE t.IdCliente IS NULL AND t.ExpiraEn>SYSUTCDATETIME()
                """),
                {"lote": dumps(lote)},
            ).scalars()
        )
    # El parámetro es una lista JSON acotada. Las versiones históricas
    # también cuentan como referencias y quedan fuera de la limpieza.
    # Si una tabla no se puede leer, falla y no se borra nada.
    referidos = set(
        conn.execute(
            text("""
        SELECT a.ClaveAlmacenamiento
        FROM OPENJSON(:lote) WITH (clave varchar(200) '$') AS m
        JOIN Clientes.ClienteArchivo a ON a.ClaveAlmacenamiento=m.clave
    """),
            {"lote": dumps(lote)},
        ).scalars()
    )
    avisos = _de_plantillas(conn, lote)
    gobierno = _de_gobierno(conn, lote)
    conn.rollback()
    return referidos | temporales | avisos | gobierno


def _de_gobierno(conn: Connection, lote: list[str]) -> set[str]:
    # También los anulados: siguen registrados
    return set(
        conn.execute(
            text("""
        SELECT d.ClaveAlmacenamiento
        FROM OPENJSON(:lote) WITH (clave varchar(200) '$') AS m
        JOIN Organizacion.DocumentoGobierno d
            ON d.ClaveAlmacenamiento=m.clave COLLATE DATABASE_DEFAULT
    """),
            {"lote": dumps(lote)},
        ).scalars()
    )


def _de_plantillas(conn: Connection, lote: list[str]) -> set[str]:
    # Su clave distingue mayúsculas: sin fijar el orden, la comparación no se admite
    return set(
        conn.execute(
            text("""
        SELECT p.Clave
        FROM OPENJSON(:lote) WITH (clave varchar(200) '$') AS m
        JOIN Notificaciones.PlantillaAdjunto p
            ON p.Clave=m.clave COLLATE Latin1_General_100_BIN2
    """),
            {"lote": dumps(lote)},
        ).scalars()
    )
